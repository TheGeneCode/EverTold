import { type Locator, type Page } from '@playwright/test';

/**
 * Press `target`, let `during` happen while the finger is down, then lift.
 *
 * WebKit relays out first and corrects the scroll position a moment later, so for that moment
 * anything above that changed height has slid the button out from under the finger. Turning scroll
 * anchoring off holds that moment open. The target is kept off the very bottom of the page, where
 * the scroll limit would hide the shift.
 */
export async function tapWhile(
	app: Page,
	target: Locator,
	during: () => Promise<void>
): Promise<void> {
	await app.addStyleTag({ content: '* { overflow-anchor: none !important; }' });
	await target.evaluate((el) => {
		el.scrollIntoView({ block: 'center' });
		window.scrollBy(0, -40);
	});
	const box = (await target.boundingBox())!;
	await app.mouse.move(box.x + box.width / 2, box.y + box.height * 0.75);
	await app.mouse.down();
	await during();
	await app.mouse.up();
}
