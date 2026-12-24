import { fileURLToPath } from 'node:url'

const getPath = (path: string) => fileURLToPath(new URL(path, import.meta.url))
const plugin = getPath('../../plugins/refinery')

// Runs the bar's tests without Claude Code, only to measure their coverage.
export default {
    esbuild: { jsx: 'transform', jsxFactory: 'h', jsxFragment: 'Fragment' },
    resolve: {
        alias: [
            { find: /^claude-code$/, replacement: getPath('claude-code.ts') },
            { find: /^claude-code\/testing$/, replacement: getPath('testing.ts') }
        ]
    },
    test: {
        dir: plugin,
        include: ['tests/*.test.tsx'],
        globals: true,
        coverage: {
            provider: 'v8',
            allowExternal: true,
            include: [`${plugin}/hooks/**`],
            // With paths from the root of the repository, as SonarQube needs them.
            reporter: ['text', ['lcov', { projectRoot: getPath('../..') }]]
        }
    }
}
