import { expect, test } from 'claude-code/testing'

const BAND = {
    plugin: 'refinery', component: 'AbovePrompt', surface: 'desktop',
    props: {
        hasSurvey: false, isCollapsed: false, isWorking: false, maxRows: 20, bodyColumns: 120,
        scroll: { offset: 0, bodyRows: 20 }, view: {}
    }
} as const
const TOOL = 'mcp__plugin_refinery_check__check'
const SCAN = 'mcp__plugin_refinery_check__scan'
const HEAD = '0123456789ab'
const END = `Checked: ${HEAD} merged into origin/main (ba9876543210)`
const READY = [
    'READY', 'It merges with origin/main without conflicts, and every step passed.', '',
    '- install: passed in 3 s: pip install x', '- test: passed in 94 s: pytest', "- SonarQube's quality gate: passed", '', END, '',
    '--- test: end of the output ---', '3 passed', 'NOT READY', '- test: FAILED in 1 s: x', '140 passed, 1 skipped', 'Tests  11 passed (11)'
].join('\n')
const issues = Array.from({ length: 7 }, (_, i) => `  - shop/a.py:${i + 1} Unused ${i} \`x\`. (python:S1481)`)
const FAILED_GATE = [
    'NOT READY', "SonarQube's quality gate failed: issues on new code: 7 (at most 0 allowed).", '',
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

test('it says what is running', async ($, on) => {
    let finish = () => {}
    let begin = () => {}
    on('tool.call', () => new Promise(resolve => {
        finish = () => resolve({ result: {}, text: READY })
        begin()
    }))

    for (const [tool, shown] of [[TOOL, /^● Checking…$/], [SCAN, /^● Scanning…$/]] as const) {
        const begun = new Promise<void>(resolve => { begin = resolve })
        const running = $.tool.call({ tool, project: '/shop' } as any)
        await begun
        const ui = await $.ui.mount(BAND)
        expect(await has(ui, shown)).toBe(true)
        expect(await ui.find({ key: 'scan' })).toBe(undefined)

        finish()
        await running
        expect(await has(ui, /^● Ready$/)).toBe(true)
        await ui.unmount()
    }
})

test('READY, on every surface, whatever the tests printed', async ($, on) => {
    setUp(on, READY)
    await call($)

    for (const surface of ['terminal', 'desktop', 'vscode', 'mobile'] as const) {
        const ui = await $.ui.mount({ ...BAND, surface } as any)

        expect(await has(ui, /● Ready$/)).toBe(true)
        expect(await has(ui, /140 passed.*Quality gate passed/)).toBe(true)
        await ui.unmount()
    }
})

test('a failed gate shows how many issues there are, not which', async ($, on) => {
    setUp(on, FAILED_GATE)
    await call($)
    const ui = await $.ui.mount(BAND)
    await ui.press({ key: 'details' })

    expect(await has(ui, /● Not ready$/)).toBe(true)
    expect(await has(ui, /^Issues on new code: 7$/)).toBe(true)
    expect(await has(ui, /^✗ Failed, 7 issues$/)).toBe(true)
    expect(await has(ui, /a\.py|Unused/)).toBe(false)
    await ui.unmount()
})

test('coverage is shown in percent, with what it needs', async ($, on) => {
    const current = setUp(on, '')

    for (const [reason, shown] of [
        ['coverage on new code: 0.0 (at least 80 required)', 'Test coverage: 0% (needs 80%)'],
        ['issues on new code: 7 (at most 0 allowed); coverage on new code: 79.96 (at least 80 required)',
            'Issues on new code: 7; test coverage: 79.9% (needs 80%)']
    ] as const) {
        current.text = `NOT READY\nSonarQube's quality gate failed: ${reason}.\n\n- SonarQube's quality gate: FAILED\n\n${END}`
        await call($)
        const ui = await $.ui.mount(BAND)

        expect((await ui.find({ type: 'Text', text: /coverage/ }))?.text.trim()).toBe(shown)
        await ui.unmount()
    }
})

test('the details are drawn on every surface', async ($, on) => {
    setUp(on, READY)
    await call($)

    for (const surface of ['terminal', 'desktop', 'vscode', 'mobile'] as const) {
        const ui = await $.ui.mount({ ...BAND, surface } as any)

        if (!await has(ui, /^Tests$/)) {
            await ui.press({ key: 'details' })
        }

        expect(await has(ui, /^✓ 140 passed, 94 s$/)).toBe(true)
        expect(await has(ui, /^✓ Passed$/)).toBe(true)
        expect(await has(ui, /^0123456 → origin\/main$/)).toBe(true)
        await ui.unmount()
    }
})

test('the commit was checked or scanned', async ($, on) => {
    const current = setUp(on, READY)
    const answers = [
        [READY, 'Checked'], [FAILED_TEST, 'Checked'],
        [READY.replace('READY', 'PASSED'), 'Scanned'], [FAILED_GATE.replace('NOT READY', 'NOT PASSED'), 'Scanned']
    ] as const
    await call($)
    const ui = await $.ui.mount(BAND)
    await ui.press({ key: 'details' })

    for (const [text, label] of answers) {
        current.text = text
        await call($)
        expect((await ui.find({ type: 'Text', text: /^(Checked|Scanned)$/ }))?.text).toBe(label)
    }

    await ui.unmount()
})

test('SonarQube did not run after a failed test', async ($, on) => {
    setUp(on, FAILED_TEST)
    await call($)
    const ui = await $.ui.mount(BAND)
    await ui.press({ key: 'details' })

    expect(await has(ui, /^✗ Failed$/)).toBe(true)
    expect(await has(ui, /^Not run$/)).toBe(true)
    expect(await has(ui, /^The test step failed with exit code 1$/)).toBe(true)
    await ui.unmount()
})

test('an approval is no result of the tests', async ($, on) => {
    setUp(on, APPROVAL)
    await call($)
    const ui = await $.ui.mount(BAND)

    expect(await has(ui, /● Needs approval$/)).toBe(true)
    await ui.unmount()
})

test('another commit makes the answer outdated', async ($, on) => {
    const current = setUp(on, READY)
    await call($)
    const ui = await $.ui.mount(BAND)
    await submit($)
    expect(await has(ui, /Outdated/)).toBe(false)

    current.head = 'ffffffffffffffff'
    await submit($)
    expect(await has(ui, /Outdated/)).toBe(true)
    await ui.unmount()
})

test('the buttons start the skills', async ($, on) => {
    const current = setUp(on, READY)
    await call($)
    const ui = await $.ui.mount(BAND)
    await ui.press({ key: 'check' })
    await ui.press({ key: 'scan' })

    expect(current.commands).toEqual(['refinery:check', 'refinery:scan'])
    await ui.unmount()
})
