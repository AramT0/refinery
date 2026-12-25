import type { Check } from '../types'

/** Reads what verdict.py's write_answer wrote; null for any other text. */
export function readAnswer(text: string, project: string): Check | null {
    // What the commands printed comes last, and may look like an answer itself.
    const [head = '', ...outputs] = text.replaceAll('\r\n', '\n').split(/\n(?=--- (?:main, )?\w+: end of the output ---\n)/)
    const [verdict = '', reason = ''] = head.split('\n')

    if (!/^(?:NOT )?(?:READY|PASSED)$|^COULD NOT CHECK$|^NEEDS APPROVAL$/.test(verdict)) {
        return null
    }

    const test = /^- test: (passed|FAILED) in (\d+) s:/m.exec(head)
    const gate = /^- SonarQube's quality gate: (passed|FAILED)$/m.exec(head)
    const checked = /^Checked: (\w+) merged into (.+) \(\w+\)$/m.exec(head)
    const output = outputs.find(part => part.startsWith('--- test:')) ?? ''
    const counts = Array.from(output.matchAll(/\b(\d+) passed\b/g), match => Number(match[1]))

    return {
        verdict,
        reason,
        test: (test?.[1] ?? null) as Check['test'],
        seconds: Number(test?.[2] ?? 0),
        // The largest one: some tools count the files too, and a project can have several tools.
        count: counts.length ? `${Math.max(...counts)} passed` : '',
        gate: (gate?.[1] ?? null) as Check['gate'],
        hasSonar: !head.includes('\nNote: SonarQube is not part of this check'),
        issueCount: gate ? (head.match(/^ {2}- /gm)?.length ?? 0) : 0,
        head: checked?.[1] ?? '',
        main: checked?.[2] ?? '',
        project
    }
}
