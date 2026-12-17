// Use the built Pages policy for nginx as well. Keep the generated config outside dist.
import { readFileSync, writeFileSync } from 'node:fs';

const [, , headersPath, templatePath, outputPath] = process.argv;
const headers = readFileSync(headersPath, 'utf8');
const policy = headers.match(/^ *Content-Security-Policy: (.+)$/m)?.[1].trim();
const template = readFileSync(templatePath, 'utf8');
const directive = /^    add_header Content-Security-Policy .+$/m;
if (!policy || /["$\\]/.test(policy) || !directive.test(template)) {
  throw new Error('Missing or unsafe Content-Security-Policy in frontend build');
}
writeFileSync(outputPath, template.replace(directive, () =>
  '    add_header Content-Security-Policy "' + policy + '" always;'
));
