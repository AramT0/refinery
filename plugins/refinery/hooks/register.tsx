import { atom, read, update } from 'claude-code'
import type { EngineInterface, Register } from 'claude-code'
import type { Check } from '../types'
import { readAnswer } from './answer'

const CHECK = 'mcp__plugin_refinery_check__check'
const SCAN = 'mcp__plugin_refinery_check__scan'
// A thin line, in cells. The terminal has only whole ones, so it gets characters.
const LINE = 0.12

const last = atom({ plugin: 'refinery', key: 'last' } as const, null)
const running = atom({ plugin: 'refinery', key: 'running' } as const, null)
const isOutdated = atom({ plugin: 'refinery', key: 'isOutdated' } as const, false)
const isOpen = atom({ plugin: 'refinery', key: 'isOpen' } as const, false)

/** Whether the project has another commit now than the checked one. A new commit on main is not noticed. */
async function compareCommit($: EngineInterface) {
    const check = await read($, last)

    if (check?.head) {
        const { exitCode, stdout } = await $.process.run(['git', 'rev-parse', 'HEAD'], { cwd: check.project })

        if (exitCode === 0) {
            await update($, isOutdated, () => !stdout.startsWith(check.head))
        }
    }
}

function isGood(check: Check) {
    return check.verdict === 'READY' || check.verdict === 'PASSED'
}

function getColor(check: Check) {
    if (isGood(check)) {
        return 'success'
    }

    return check.verdict.startsWith('NOT ') ? 'error' : 'warning'
}

/** "NOT READY" → "Not ready" */
function capitalize(text: string) {
    return text.charAt(0).toUpperCase() + text.slice(1).toLowerCase()
}

/** The answer in a few words, for the bar's one line. */
function summarize(check: Check) {
    if (isGood(check)) {
        return [check.test && (check.count || 'Tests passed'), check.gate && 'Quality gate passed'].filter(Boolean).join('  ·  ')
    }

    // Short, because the chat has the whole answer.
    const reason = check.reason
        .replace(/^SonarQube's quality gate failed: /, '')
        // Rounded down, so that 79.96 does not look like the 80 it needs.
        .replace(/\bcoverage on new code: ([\d.]+) \(at least ([\d.]+) required\)/, (_, actual, needed) => (
            `test coverage: ${Math.floor(Number(actual) * 10) / 10}% (needs ${needed}%)`
        ))
        .replace(/ \(at (?:most|least) [^()]*\)/g, '')
        .replace(/\.$/, '')

    return reason.charAt(0).toUpperCase() + reason.slice(1)
}

type Value = { label: string; value: string; color: 'success' | 'error' | 'inactive' | 'suggestion' }

function describeTests(check: Check): Value {
    if (!check.test) {
        return { label: 'Tests', value: 'Not run', color: 'inactive' }
    }

    return check.test === 'passed'
        ? { label: 'Tests', value: `✓ ${check.count || 'Passed'}, ${check.seconds} s`, color: 'success' }
        : { label: 'Tests', value: '✗ Failed', color: 'error' }
}

function describeSonar(check: Check): Value {
    if (!check.gate) {
        return { label: 'SonarQube', value: check.hasSonar ? 'Not run' : 'Not used', color: 'inactive' }
    }

    const noun = check.issueCount === 1 ? 'issue' : 'issues'
    const issues = check.issueCount ? `, ${check.issueCount} ${noun}` : ''

    return check.gate === 'passed'
        ? { label: 'SonarQube', value: `✓ Passed${issues}`, color: 'success' }
        : { label: 'SonarQube', value: `✗ Failed${issues}`, color: 'error' }
}

function getValues(check: Check): Value[] {
    const values = [describeTests(check), describeSonar(check)]

    if (check.head) {
        // Only a scan answers PASSED or NOT PASSED.
        const label = check.verdict.endsWith('PASSED') ? 'Scanned' : 'Checked'
        values.push({ label, value: `${check.head.slice(0, 7)} → ${check.main}`, color: 'suggestion' })
    }

    return values
}

export const register: Register = on => {
    on('tool.call', { tool: [CHECK, SCAN] }, async ($, e, next) => {
        await update($, running, () => (e.tool === SCAN ? 'Scanning' : 'Checking'))

        try {
            const ran = await next(e)
            const project = 'project' in e && typeof e.project === 'string' ? e.project : ''
            const check = readAnswer(ran.text ?? '', project)

            if (check) {
                await update($, last, () => check)
                await update($, isOutdated, () => false)
            }

            return ran
        } finally {
            await update($, running, () => null)
        }
    })

    on('prompt.submit', async ($, e, next) => {
        await compareCommit($)

        return next(e)
    })

    on('turn.complete', async ($, e, next) => {
        if (e.agentId === undefined) {
            // A check that was cut off, for example by a reload, must not look as if it still runs.
            await update($, running, () => null)
        }

        await compareCommit($)

        return next(e)
    })

    on('ui.render', { component: 'AbovePrompt' }, async ($, e, next) => {
        const check = await read($, last)
        const activity = await read($, running)

        // Hidden until the first check of the session.
        if (e.props.hasSurvey || (!check && !activity)) {
            return next(e)
        }

        const { Box, Button, Text } = $.ui.resolve(e)
        const isTerminal = e.surface === 'terminal'
        const width = isTerminal ? e.props.bodyColumns : undefined

        if (activity || !check) {
            return (
                <Box flexDirection="row" alignItems="center" gap={2} width={width}>
                    <Text color="suggestion" bold>● {activity}…</Text>
                    <Text dimColor>This can take a few minutes</Text>
                </Box>
            )
        }

        const open = await read($, isOpen)
        const outdated = await read($, isOutdated)
        const values = getValues(check)

        return (
            <Box flexDirection="column" gap={1} width={width}>
                <Box flexDirection="row" alignItems="center" gap={2}>
                    <Box flexShrink={0}>
                        <Text color={outdated ? 'inactive' : getColor(check)} bold>● {capitalize(check.verdict)}</Text>
                    </Box>
                    <Box flexGrow={1} flexShrink={1} minWidth={0}>
                        <Text color={outdated ? 'warning' : undefined} dimColor={!outdated} wrap="truncate-end">
                            {outdated ? 'Outdated: the project is on another commit now' : summarize(check)}
                        </Text>
                    </Box>
                    <Box flexDirection="row" flexShrink={0} gap={1}>
                        <Button key="check" plain label="Check" onPress={() => $.command.run({ command: 'refinery:check' })} />
                        <Button key="scan" plain label="Scan" onPress={() => $.command.run({ command: 'refinery:scan' })} />
                        <Button key="details" plain dimColor label={open ? 'Hide' : 'Details'} onPress={() => update($, isOpen, now => !now)} />
                    </Box>
                </Box>
                {open && (
                    <Box flexDirection="row" alignItems="stretch" width="100%">
                        {values.flatMap(({ label, value, color }, index) => [
                            index > 0 && (isTerminal
                                ? <Box key={`${label} line`} flexShrink={0}><Text dimColor>{'│\n│'}</Text></Box>
                                : <Box key={`${label} line`} flexShrink={0} width={LINE} backgroundColor="promptBorder" />),
                            <Box key={label} flexDirection="column" alignItems="center" flexGrow={1} flexShrink={1} minWidth={0} width={`${Math.floor(100 / values.length)}%`}>
                                <Text dimColor size="caption">{label}</Text>
                                <Text color={color} bold wrap="truncate-end">{value}</Text>
                            </Box>
                        ])}
                    </Box>
                )}
            </Box>
        )
    })
}
