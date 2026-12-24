import { atom, read, update } from 'claude-code'
import type { EngineInterface, Register } from 'claude-code'
import type { Check } from '../types'
import { groupIssues, readAnswer } from './answer'

const TOOLS = ['mcp__plugin_refinery_check__merge_ready', 'mcp__plugin_refinery_check__scan_only'] as const
const SHOWN_ISSUES = 5
const SHOWN_LINES = 4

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

    // The verdict and the details say already that it is the quality gate.
    const reason = check.reason.replace(/^SonarQube's quality gate failed: /, '').replace(/ \([^()]*\)/g, '').replace(/\.$/, '')

    return reason.charAt(0).toUpperCase() + reason.slice(1)
}

type Value = { label: string; value: string; color?: 'success' | 'error' }

function getValues(check: Check): Value[] {
    const values: Value[] = []

    if (!check.test) {
        values.push({ label: 'Tests', value: 'Not run' })
    } else if (check.test === 'passed') {
        values.push({ label: 'Tests', value: `✓ ${check.count || 'Passed'}, ${check.seconds} s`, color: 'success' })
    } else {
        values.push({ label: 'Tests', value: '✗ Failed', color: 'error' })
    }

    if (check.gate) {
        const hasPassed = check.gate === 'passed'
        values.push({ label: 'SonarQube', value: hasPassed ? '✓ Passed' : '✗ Failed', color: hasPassed ? 'success' : 'error' })
    } else {
        values.push({ label: 'SonarQube', value: check.hasSonar ? 'Not run' : 'Not used' })
    }

    if (check.head) {
        values.push({ label: 'Checked', value: `${check.head.slice(0, 7)} → ${check.main}` })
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
        const width = e.surface === 'terminal' ? e.props.bodyColumns : undefined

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
        const groups = groupIssues(check.issues)
        const hidden = groups.slice(SHOWN_ISSUES).reduce((sum, group) => sum + group.lines.length, 0)
        // The line above shows a single reason already, and the list says more than its number.
        const showsReason = !isGood(check) && (check.issues.length === 0 || check.reason.includes(';'))

        return (
            <Box flexDirection="column" gap={1} width={width}>
                <Box flexDirection="row" alignItems="center" gap={2}>
                    <Box flexShrink={0}>
                        <Text color={outdated ? 'inactive' : getColor(check)} bold>● {capitalize(check.verdict)}</Text>
                    </Box>
                    <Box flexGrow={1} flexShrink={1} minWidth={0}>
                        <Text dimColor wrap="truncate-end">{outdated ? 'Outdated: the project is on another commit now' : summarize(check)}</Text>
                    </Box>
                    <Box flexDirection="row" flexShrink={0} gap={1}>
                        <Button key="check" plain label="Check" onPress={() => $.command.run({ command: 'refinery:merge-ready' })} />
                        <Button key="scan" plain label="Scan" onPress={() => $.command.run({ command: 'refinery:scan-only' })} />
                        <Button key="details" plain dimColor label={open ? 'Hide' : 'Details'} onPress={() => update($, isOpen, now => !now)} />
                    </Box>
                </Box>
                {open && (
                    <Box flexDirection="row" gap={4}>
                        {getValues(check).map(({ label, value, color }) => (
                            <Box key={label} flexDirection="column">
                                <Text dimColor size="caption">{label}</Text>
                                <Text color={color} bold>{value}</Text>
                            </Box>
                        ))}
                    </Box>
                )}
                {open && showsReason && <Text>{check.reason}</Text>}
                {open && groups.length > 0 && (
                    <Box flexDirection="column">
                        {groups.slice(0, SHOWN_ISSUES).map(({ message, file, lines }) => (
                            <Box key={`${file} ${message}`} flexDirection="row" gap={2}>
                                <Box flexGrow={1} flexShrink={1} minWidth={0}>
                                    <Text wrap="truncate-end">{message}</Text>
                                </Box>
                                <Box flexShrink={0}>
                                    <Text dimColor>{file.split('/').at(-1)}:{lines.slice(0, SHOWN_LINES).join(', ')}{lines.length > SHOWN_LINES ? ', …' : ''}</Text>
                                </Box>
                            </Box>
                        ))}
                        {hidden > 0 && <Text dimColor size="caption">+{hidden} more in the chat</Text>}
                    </Box>
                )}
            </Box>
        )
    }).catch(($, e, next) => next(e))
}
