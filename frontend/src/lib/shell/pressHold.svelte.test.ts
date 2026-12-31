import { flushSync } from 'svelte';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { holdDuringPress } from '#lib/shell/pressHold.svelte.ts';
import { pointer } from '#lib/testing/pointer.ts';

let source = $state('before');
let seen: string[] = [];
let stop: () => void;

function change(next: string): void {
	source = next;
	flushSync();
}

function wait(ms: number): void {
	vi.advanceTimersByTime(ms);
	flushSync();
}

beforeEach(() => {
	vi.useFakeTimers();
	source = 'before';
	seen = [];
	stop = $effect.root(() => {
		const held = holdDuringPress(() => source);
		$effect(() => {
			seen.push(held.current);
		});
	});
	flushSync();
});

afterEach(() => {
	pointer('pointercancel');
	vi.runAllTimers();
	stop();
	vi.useRealTimers();
});

describe('holdDuringPress', () => {
	it('follows the source when nothing is pressed', () => {
		change('after');
		expect(seen).toEqual(['before', 'after']);
	});

	it('holds through the press and the click, then shows only the latest value', () => {
		pointer('pointerdown');
		change('one');
		change('two');
		pointer('pointerup');
		pointer('click');
		expect(seen).toEqual(['before']);

		wait(0);
		expect(seen).toEqual(['before', 'two']);
	});

	it('lets go shortly after a lift that produces no click', () => {
		pointer('pointerdown');
		change('after');
		pointer('pointerup');
		wait(399);
		expect(seen).toEqual(['before']);
		wait(1);
		expect(seen).toEqual(['before', 'after']);
	});

	it('stays held when a second press starts before the first has let go', () => {
		pointer('pointerdown');
		pointer('pointerup');
		pointer('pointerdown');
		change('after');
		wait(5000);
		expect(seen).toEqual(['before']);
	});

	it.each(['pointercancel', 'blur'])('lets go on %s, when no click is coming', (type) => {
		pointer('pointerdown');
		change('after');
		if (type === 'blur') window.dispatchEvent(new Event('blur'));
		else pointer(type);
		wait(0);
		expect(seen).toEqual(['before', 'after']);
	});

	it.each([{ button: 2 }, { isPrimary: false }])('ignores a press with %o', (init) => {
		pointer('pointerdown', init);
		change('after');
		expect(seen).toEqual(['before', 'after']);
	});

	it('shows a first value even when it is created mid-press', () => {
		pointer('pointerdown');
		const values: string[] = [];
		const end = $effect.root(() => {
			const late = holdDuringPress(() => source);
			$effect(() => {
				values.push(late.current);
			});
		});
		flushSync();
		change('after');
		expect(values).toEqual(['before']);
		end();
	});
});
