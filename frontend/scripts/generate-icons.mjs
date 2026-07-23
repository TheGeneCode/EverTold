/**
 * Render the app icons from `static/icons/icon.svg`.
 *
 * Playwright's Chromium is already a dev dependency (e2e), so the icons are generated with it
 * rather than pulling in a native image toolchain nobody else in the repo needs. The output is
 * committed — this script exists to make the icons reproducible, not to run on every build.
 *
 *   npm run icons
 */
import { chromium } from '@playwright/test';
import { readFile, writeFile } from 'node:fs/promises';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';

const iconsDir = join(dirname(fileURLToPath(import.meta.url)), '..', 'static', 'icons');

/**
 * `inset` is the fraction of the canvas the artwork is shrunk to, on the same opaque
 * background. Android's adaptive-icon mask can crop up to the outer 10% on each side, so the
 * maskable variant keeps the book well inside that safe zone; the rest render full-bleed.
 */
const targets = [
	{ file: 'icon-192.png', size: 192, inset: 1 },
	{ file: 'icon-512.png', size: 512, inset: 1 },
	{ file: 'icon-512-maskable.png', size: 512, inset: 0.8 },
	{ file: 'apple-touch-icon.png', size: 180, inset: 1 }
];

// The source declares a fixed 512px box so it is viewable on its own; scaling it to each
// target means handing the layout box the sizing instead, via the viewBox.
const source = (await readFile(join(iconsDir, 'icon.svg'), 'utf8')).replace(
	'width="512" height="512"',
	'width="100%" height="100%"'
);
const browser = await chromium.launch();

try {
	for (const { file, size, inset } of targets) {
		const page = await browser.newPage({
			viewport: { width: size, height: size },
			deviceScaleFactor: 1
		});
		await page.setContent(
			`<!doctype html><html><body style="margin:0;background:#171717">
				<div style="width:${size}px;height:${size}px;display:flex;align-items:center;justify-content:center">
					<div style="width:${size * inset}px;height:${size * inset}px">${source}</div>
				</div>
			</body></html>`
		);
		await writeFile(join(iconsDir, file), await page.screenshot({ omitBackground: false }));
		await page.close();
		console.log(`wrote ${file} (${size}x${size})`);
	}
} finally {
	await browser.close();
}
