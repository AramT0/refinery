import { atom, read, update } from 'claude-code'
import type { EngineInterface, Register } from 'claude-code'
import type { Check } from '../types'
import { readAnswer } from './answer'

const TOOLS = ['mcp__plugin_refinery_check__merge_ready', 'mcp__plugin_refinery_check__scan_only'] as const
// A thin line, in cells. The terminal has only whole ones, so it gets characters.
const LINE = 0.12

const last = atom({ plugin: 'refinery', key: 'last' } as const, null)
const isRunning = atom({ plugin: 'refinery', key: 'isRunning' } as const, false)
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
    const reason = check.reason.replace(/^SonarQube's quality gate failed: /, '').replace(/ \([^()]*\)/g, '').replace(/\.$/, '')

    return reason.charAt(0).toUpperCase() + reason.slice(1)
}

type Value = { label: string; value: string; color: 'success' | 'error' | 'inactive' | 'suggestion' }

function getValues(check: Check): Value[] {
    const values: Value[] = []

    if (!check.test) {
        values.push({ label: 'Tests', value: 'Not run', color: 'inactive' })
    } else if (check.test === 'passed') {
        values.push({ label: 'Tests', value: `✓ ${check.count || 'Passed'}, ${check.seconds} s`, color: 'success' })
    } else {
        values.push({ label: 'Tests', value: '✗ Failed', color: 'error' })
    }

    if (check.gate) {
        const hasPassed = check.gate === 'passed'
        const issues = check.issueCount ? `, ${check.issueCount} ${check.issueCount === 1 ? 'issue' : 'issues'}` : ''
        values.push({
            label: 'SonarQube', value: (hasPassed ? '✓ Passed' : '✗ Failed') + issues, color: hasPassed ? 'success' : 'error'
        })
    } else {
        values.push({ label: 'SonarQube', value: check.hasSonar ? 'Not run' : 'Not used', color: 'inactive' })
    }

    if (check.head) {
        values.push({ label: 'Checked', value: `${check.head.slice(0, 7)} → ${check.main}`, color: 'suggestion' })
    }

    return values
}

export const register: Register = on => {
    on('tool.call', { tool: TOOLS }, async ($, e, next) => {
        await update($, isRunning, () => true)

        try {
            const ran = await next(e)
            const check = readAnswer(ran.text ?? '', String((e as { project?: unknown }).project ?? ''))

            if (check) {
                await update($, last, () => check)
                await update($, isOutdated, () => false)
            }

            return ran
        } finally {
            await update($, isRunning, () => false)
        }
    }).catch(($, e, next) => next(e))

    on('prompt.submit', async ($, e, next) => {
        await compareCommit($)

        return next(e)
    }).catch(($, e, next) => next(e))

    on('turn.complete', async ($, e, next) => {
        if (e.agentId === undefined) {
            // A check that was cut off, for example by a reload, must not look as if it still runs.
            await update($, isRunning, () => false)
        }

        await compareCommit($)

        return next(e)
    }).catch(($, e, next) => next(e))

    on('ui.render', { component: 'AbovePrompt' }, async ($, e, next) => {
        const check = await read($, last)
        const running = await read($, isRunning)

        // Hidden until the first check of the session.
        if (e.props.hasSurvey || (!check && !running)) {
            return next(e)
        }

        const { Box, Button, Text } = $.ui.resolve(e)
        const isTerminal = e.surface === 'terminal'
        const width = isTerminal ? e.props.bodyColumns : undefined

        if (running || !check) {
            return (
                <Box flexDirection="row" alignItems="center" gap={2} width={width}>
                    <Text color="suggestion" bold>● Checking…</Text>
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
                        <Button key="check" plain label="Check" onPress={() => $.command.run({ command: 'refinery:merge-ready' })} />
                        <Button key="scan" plain label="Scan" onPress={() => $.command.run({ command: 'refinery:scan-only' })} />
                        <Button key="details" plain dimColor label={open ? 'Hide' : 'Details'} onPress={() => update($, isOpen, now => !now)} />
                    </Box>
                </Box>
                {open && (isTerminal
                    ? <Text dimColor>{'─'.repeat(e.props.bodyColumns)}</Text>
                    : <Box width="100%" height={LINE} backgroundColor="promptBorder" />)}
                {open && (
                    <Box flexDirection="row" alignItems="stretch" width="100%">
                        {values.flatMap(({ label, value, color }, index) => [
                            index > 0 && (isTerminal
                                ? <Text dimColor>{'│\n│'}</Text>
                                : <Box flexShrink={0} width={LINE} backgroundColor="promptBorder" />),
                            <Box key={label} flexDirection="column" alignItems="center" flexGrow={1} flexShrink={1} minWidth={0} width={`${Math.floor(100 / values.length)}%`}>
                                <Text dimColor size="caption">{label}</Text>
                                <Text color={color} bold wrap="truncate-end">{value}</Text>
                            </Box>
                        ])}
                    </Box>
                )}
            </Box>
        )
    }).catch(($, e, next) => next(e))
}
