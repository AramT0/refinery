import { expect, test } from 'claude-code/testing'

const BAND = {
    plugin: 'refinery', component: 'AbovePrompt', surface: 'desktop',
    props: {
        hasSurvey: false, isCollapsed: false, isWorking: false, maxRows: 20, bodyColumns: 120,
        scroll: { offset: 0, bodyRows: 20 }, view: {}
    }
} as const
const TOOL = 'mcp__plugin_refinery_check__merge_ready'
const HEAD = '0123456789ab'
const END = `Checked: ${HEAD} merged into origin/main (ba9876543210)`
const READY = [
    'READY', 'It merges with origin/main without conflicts, and every step passed.', '',
    '- install: passed in 3 s: pip install x', '- test: passed in 94 s: pytest', "- SonarQube's quality gate: passed", '', END, '',
    '--- test: end of the output ---', '3 passed', 'NOT READY', '- test: FAILED in 1 s: x', '140 passed, 1 skipped'
].join('\n')
const issues = Array.from({ length: 7 }, (_, i) => `  - a.py:${i + 1} Unused.`)
const FAILED_GATE = [
    'NOT READY', "SonarQube's quality gate failed: issues on new code: 7.", '',
    '- test: passed in 5 s: go test', "- SonarQube's quality gate: FAILED", ...issues, '', END
].join('\n')
const FAILED_TEST = [
    'NOT READY', 'The test step failed with exit code 1.', '', '- test: FAILED in 5 s: pytest', '', END
].join('\n')
const APPROVAL = 'NEEDS APPROVAL\nThe user has not approved these commands for this project yet:\n\n- test: pytest'

/** Stands for the engine. current.text: the tool's answer; current.head: the project's commit. */
function setUp(on: any, text: string) {
    const current = { text, head: `${HEAD}cdef`, commands: [] as string[] }
    on('tool.call', () => ({ result: {}, text: current.text }))
    on('process.run', () => ({ value: { exitCode: 0, stdout: `${current.head}\n`, stderr: '' } }))
    on('prompt.submit', (_: any, e: any) => ({ text: e.text }))
    on('command.run', (_: any, e: any) => { current.commands.push(e.command); return { text: '' } })
    on('ui.render', ($: any, e: any) => { const { Text } = $.ui.resolve(e); return <Text>nothing</Text> })

    return current
}

const call = ($: any) => $.tool.call({ tool: TOOL, project: '/shop' })
const submit = ($: any) => $.prompt.submit({ text: 'hello', wait: false, origin: { kind: 'composer' } })
const has = async (ui: any, text: RegExp) => (await ui.find({ type: 'Text', text })) !== undefined

test('it is hidden until the first check, also after a text that is no answer', async ($, on) => {
    setUp(on, 'project must be the absolute path of a folder.')
    await call($)
    const ui = await $.ui.mount(BAND)

    expect(await has(ui, /nothing/)).toBe(true)
    await ui.unmount()
})

test('READY, on every surface, whatever the tests printed', async ($, on) => {
    setUp(on, READY)
    await call($)

    for (const surface of ['terminal', 'desktop', 'vscode', 'mobile'] as const) {
        const ui = await $.ui.mount({ ...BAND, surface } as any)

        expect(await has(ui, /● READY$/)).toBe(true)
        expect(await has(ui, /140 passed in 94 s.*quality gate passed/)).toBe(true)
        await ui.unmount()
    }
})

test('a failed gate lists the first issues in the details', async ($, on) => {
    setUp(on, FAILED_GATE)
    await call($)
    const ui = await $.ui.mount(BAND)
    expect(await has(ui, /a\.py:1 /)).toBe(false)
    await ui.press({ key: 'details' })

    expect(await has(ui, /● NOT READY$/)).toBe(true)
    expect(await has(ui, /✗ quality gate failed, 7 issues/)).toBe(true)
    expect(await has(ui, /a\.py:5 /)).toBe(true)
    expect(await has(ui, /a\.py:6 /)).toBe(false)
    expect(await has(ui, /\+2 more/)).toBe(true)
    await ui.unmount()
})

test('SonarQube did not run after a failed test', async ($, on) => {
    setUp(on, FAILED_TEST)
    await call($)
    const ui = await $.ui.mount(BAND)
    await ui.press({ key: 'details' })

    expect(await has(ui, /Tests: ✗ failed/)).toBe(true)
    expect(await has(ui, /SonarQube: – not run/)).toBe(true)
    await ui.unmount()
})

test('an approval is no result of the tests', async ($, on) => {
    setUp(on, APPROVAL)
    await call($)
    const ui = await $.ui.mount(BAND)

    expect(await has(ui, /● NEEDS APPROVAL$/)).toBe(true)
    await ui.unmount()
})

test('another commit makes the answer outdated', async ($, on) => {
    const current = setUp(on, READY)
    await call($)
    const ui = await $.ui.mount(BAND)
    await submit($)
    expect(await has(ui, /outdated/)).toBe(false)

    current.head = 'ffffffffffffffff'
    await submit($)
    expect(await has(ui, /READY \(outdated/)).toBe(true)
    await ui.unmount()
})

test('the buttons start the skills', async ($, on) => {
    const current = setUp(on, READY)
    await call($)
    const ui = await $.ui.mount(BAND)
    await ui.press({ key: 'check' })
    await ui.press({ key: 'scan' })

    expect(current.commands).toEqual(['refinery:merge-ready', 'refinery:scan-only'])
    await ui.unmount()
})
