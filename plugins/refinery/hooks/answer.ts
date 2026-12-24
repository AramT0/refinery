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

    return {
        verdict,
        reason,
        test: (test?.[1] ?? null) as Check['test'],
        seconds: Number(test?.[2] ?? 0),
        // The last one: some tools count the files first.
        count: output.match(/\b\d+ passed\b/g)?.at(-1) ?? '',
        gate: (gate?.[1] ?? null) as Check['gate'],
        hasSonar: !head.includes('\nNote: SonarQube is not part of this check'),
        issues: gate ? [...head.matchAll(/^ {2}- (.+)$/gm)].map(match => match[1] ?? '') : [],
        head: checked?.[1] ?? '',
        main: checked?.[2] ?? '',
        project
    }
}

export type IssueGroup = { message: string; file: string; lines: string[] }

/** The same problem in the same file becomes one entry. issues: "shop/a.py:3 Unused. (python:S1481)" */
export function groupIssues(issues: string[]): IssueGroup[] {
    const groups = new Map<string, IssueGroup>()

    for (const issue of issues) {
        const [, file = '', line = '', text = issue] = /^(.+?):(\d+) (.*)$/.exec(issue) ?? []
        // Without the rule's name, which the chat shows.
        const message = text.replace(/ \([\w-]+:\w+\)$/, '').replaceAll('`', '')
        const key = `${file} ${message}`
        const group = groups.get(key) ?? { message, file, lines: [] }
        group.lines.push(line)
        groups.set(key, group)
    }

    return [...groups.values()]
}
