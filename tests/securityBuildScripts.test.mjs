import assert from 'node:assert/strict';
import { existsSync, readFileSync } from 'node:fs';
import { test } from 'node:test';

const root = new URL('../', import.meta.url);
const read = (path) => readFileSync(new URL(path, root), 'utf8');

test('frontend commands do not invoke the removed startup loader', () => {
  const { scripts } = JSON.parse(read('package.json'));
  assert.equal(scripts.dev, 'vite');
  assert.equal(scripts.build, 'tsc -b && vite build');
  assert.equal(scripts.lint, 'eslint .');
  for (const command of Object.values(scripts)) {
    assert.doesNotMatch(command, /\bnode\s+(?:\.\/)?init\b/);
  }
});

test('ESLint config contains no injected execution bridge or hidden loader', () => {
  const config = read('eslint.config.js');
  assert.match(config, /export default tseslint\.config\(/);
  assert.doesNotMatch(config, /createRequire|child_process|\beval\s*\(|\bFunction\s*\(|[\t ]{100,}/);
});

test('Django entry points do not import the removed remote execution modules', () => {
  for (const path of ['ymca_api/manage.py', 'ymca_api/backend/asgi.py']) {
    assert.doesNotMatch(read(path), /\butils\.(?:session|transport)\b/);
  }
  for (const path of ['init', 'ymca_api/utils/session.py', 'ymca_api/backend/utils/session.py',
    'ymca_api/utils/transport.py', 'ymca_api/backend/utils/transport.py']) {
    assert.equal(existsSync(new URL(path, root)), false, path);
  }
});
