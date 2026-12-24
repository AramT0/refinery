/** Stands for the module "claude-code" that Claude Code gives a mod: the values a mod remembers. */

type Atom = { key: string; initial: unknown }
type Engine = { values: Map<string, unknown> }

export const atom = (ref: { key: string }, initial: unknown): Atom => ({ key: ref.key, initial })

export const read = async ($: Engine, { key, initial }: Atom) => ($.values.has(key) ? $.values.get(key) : initial)

export async function update($: Engine, target: Atom, change: (value: unknown) => unknown) {
    $.values.set(target.key, change(await read($, target)))
}
