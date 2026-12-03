#!/usr/bin/env node
/**
 * Generate expo-router's typed-route declarations (.expo/types/router.d.ts) without starting a
 * dev server, so `tsc` checks every in-app link — locally and in CI, where .expo/ is absent.
 * Uses the same generator `expo start` runs. If it can't be found (a future Expo layout), it
 * warns and leaves routes untyped instead of failing the build.
 */
const fs = require('fs');
const path = require('path');

const root = path.resolve(__dirname, '..');
process.env.EXPO_ROUTER_APP_ROOT = path.join(root, 'src/app');

const envFile = path.join(root, 'expo-env.d.ts');
if (!fs.existsSync(envFile)) {
  fs.writeFileSync(envFile, '/// <reference types="expo/types" />\n\n// NOTE: This file should not be edited and should be in your git ignore');
}

let cliDir;
try {
  cliDir = path.dirname(require.resolve('@expo/cli/package.json', { paths: [path.dirname(require.resolve('expo/package.json', { paths: [root] }))] }));
} catch {
  cliDir = root;
}
let typedRoutes;
try {
  typedRoutes = require(require.resolve('@expo/router-server/build/typed-routes', { paths: [cliDir, root] }));
} catch (err) {
  console.warn(`typegen-routes: generator not found, routes stay untyped (${err.message})`);
  process.exit(0);
}
typedRoutes.regenerateDeclarations(path.join(root, '.expo/types'), {});
console.log('typegen-routes: wrote .expo/types/router.d.ts');
