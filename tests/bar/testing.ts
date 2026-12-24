/**
 * Stands for "claude-code/testing", with only what the bar's tests use. The real one, which
 * `claude plugin test` uses, also checks what Claude Code would refuse.
 */

import { register } from '../../plugins/refinery/hooks/register'

type Data = Record<string, any>
type Hook = ($: Data, e: Data, next: (e: Data) => Promise<any>) => any
type Entry = { event: string; matcher: Data; hook: Hook }
type Node = { type: string; props: Data; children: unknown[] }

const Global = globalThis as Data
Global.h = (type: string, props: Data | null, ...children: unknown[]): Node => (
    { type, props: props ?? {}, children: children.flat(Infinity) }
)

export const expect = Global.expect

function collect(entries: Entry[]) {
    return (event: string, ...rest: [Hook] | [Data, Hook]) => {
        const [matcher, hook] = rest.length === 2 ? rest : [{}, rest[0]]
        entries.push({ event, matcher, hook })
    }
}

const fits = ({ event, matcher }: Entry, name: string, e: Data) => (
    event === name && Object.entries(matcher).every(([key, value]) => [value].flat().includes(e[key]))
)

const isNode = (value: unknown): value is Node => typeof value === 'object' && value !== null

function getText(value: unknown): string {
    if (isNode(value)) {
        return value.children.map(getText).join('')
    }

    return typeof value === 'string' || typeof value === 'number' ? String(value) : ''
}

const getNodes = (value: unknown): Node[] => (isNode(value) ? [value, ...value.children.flatMap(getNodes)] : [])

function createEngine() {
    const mod: Entry[] = []
    const beneath: Entry[] = []
    register(collect(mod) as any, {} as any)

    // The mod's hooks come first, then those of the test, which stand for Claude Code.
    const raise = (name: string, event: Data) => {
        const hooks = [...mod, ...beneath].filter(entry => fits(entry, name, event)).map(entry => entry.hook)
        const run = async (index: number, e: Data): Promise<any> => hooks[index]?.($, e, changed => run(index + 1, changed))

        return run(0, event)
    }

    const mount = async (site: Data) => {
        const find = async ({ type, key, text }: { type?: string; key?: string; text?: RegExp }) => {
            const node = getNodes(await raise('ui.render', site)).find(each => (
                (!type || each.type === type) && (!key || each.props.key === key) && (!text || text.test(getText(each)))
            ))

            return node && { ...node, text: getText(node) }
        }

        return {
            find,
            press: async ({ key }: { key: string }) => (await find({ type: 'Button', key }))?.props.onPress(),
            unmount: async () => {}
        }
    }

    const $: Data = {
        values: new Map(),
        tool: { call: (e: Data) => raise('tool.call', e) },
        prompt: { submit: (e: Data) => raise('prompt.submit', e) },
        command: { run: (e: Data) => raise('command.run', e) },
        process: { run: async (argv: string[], init: Data) => (await raise('process.run', { argv, ...init })).value },
        ui: { mount, resolve: () => ({ Box: 'Box', Button: 'Button', Text: 'Text' }) }
    }

    return { $, on: collect(beneath) }
}

export const test = (name: string, run: ($: Data, on: Data) => Promise<void>) => Global.test(name, () => {
    const { $, on } = createEngine()

    return run($, on)
})
