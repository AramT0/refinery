/** What the bar shows of one answer of check.py. */
export type Check = {
    verdict: string
    reason: string
    /** The step's result, null when it did not run. */
    test: 'passed' | 'FAILED' | null
    seconds: number
    /** "140 passed", when the test tool printed something like it. */
    count: string
    gate: 'passed' | 'FAILED' | null
    /** False when the project's settings leave SonarQube out. */
    hasSonar: boolean
    /** How many the answer lists. */
    issueCount: number
    /** The first 12 characters of the checked commit; empty when there was no check. */
    head: string
    main: string
    project: string
}

declare module 'claude-code' {
    interface PluginState {
        refinery: { last: Check | null; running: 'Checking' | 'Scanning' | null; isOutdated: boolean; isOpen: boolean }
    }
}
