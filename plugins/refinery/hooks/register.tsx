import { atom, read, update } from 'claude-code'
import type { EngineInterface, Register } from 'claude-code'
import type { Check } from '../types'
import { readAnswer } from './answer'

const TOOLS = ['mcp__plugin_refinery_check__merge_ready', 'mcp__plugin_refinery_check__scan_only'] as const
const SHOWN_ISSUES = 5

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

function getColor(verdict: string) {
    if (verdict === 'READY' || verdict === 'PASSED') {
        return 'success'
    }

    return verdict.startsWith('NOT ') ? 'error' : 'warning'
}

function describeTests(check: Check) {
    if (!check.test) {
        return '– not run'
    }

    return check.test === 'passed' ? `✓ ${check.count || 'passed'} in ${check.seconds} s` : '✗ failed'
}

function describeSonar(check: Check) {
    if (!check.gate) {
        return check.hasSonar ? '– not run' : '– not used in this project'
    }

    const issues = check.issues.length ? `, ${check.issues.length} issues listed` : ''

    return (check.gate === 'passed' ? '✓ quality gate passed' : '✗ quality gate failed') + issues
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
        const open = await read($, isOpen)
        const outdated = await read($, isOutdated)
        const color = running || !check || outdated ? 'inactive' : getColor(check.verdict)
        const title = running || !check ? 'Refinery is checking…' : check.verdict + (outdated ? ' (outdated: other commit)' : '')
        const isGood = check?.verdict === 'READY' || check?.verdict === 'PASSED'
        const summary = check && isGood
            ? [check.test && describeTests(check), check.gate && describeSonar(check)].filter(Boolean).join('   ')
            : check?.reason

        return (
            <Box flexDirection="column" width={e.surface === 'terminal' ? e.props.bodyColumns : undefined}>
                <Box flexDirection="row" alignItems="center" gap={2}>
                    <Text color={color} bold>● {title}</Text>
                    {!running && <Box flexShrink={1}><Text dimColor wrap="truncate-end">{summary}</Text></Box>}
                    <Box flexGrow={1} />
                    {!running && <Button key="check" plain label="Check" onPress={() => $.command.run({ command: 'refinery:merge-ready' })} />}
                    {!running && <Button key="scan" plain label="Scan" onPress={() => $.command.run({ command: 'refinery:scan-only' })} />}
                    {check && <Button key="details" plain label={open ? 'Close' : 'Details'} onPress={() => update($, isOpen, now => !now)} />}
                </Box>
                {open && check && !running && (
                    <Box flexDirection="column">
                        <Text>{check.reason}</Text>
                        <Text>Tests: {describeTests(check)}</Text>
                        <Text>SonarQube: {describeSonar(check)}</Text>
                        {check.issues.slice(0, SHOWN_ISSUES).map(issue => <Text dimColor wrap="truncate-end">    {issue}</Text>)}
                        {check.issues.length > SHOWN_ISSUES && <Text dimColor>    +{check.issues.length - SHOWN_ISSUES} more in the chat</Text>}
                        {check.head && <Text dimColor>Checked: {check.head} merged into {check.main}</Text>}
                    </Box>
                )}
            </Box>
        )
    }).catch(($, e, next) => next(e))
}
