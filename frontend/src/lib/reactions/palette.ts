/**
 * The five defaults, and the grid behind "More…".
 *
 * Bundled rather than fetched: CLAUDE.md rules out CDN assets, and an emoji-picker dependency
 * would be one. Forty-odd warm, unambiguous choices cover what a family reaching for something
 * other than a heart actually wants; anything beyond them goes through the free-entry field, so
 * "any emoji you like" stays true without shipping the whole Unicode table.
 *
 * `DEFAULTS` carry their English name here rather than reading it off a mirrored row: the bar
 * must be right on the very first paint, before any reaction exists to read a `label` from.
 */

export interface DefaultReaction {
	emoji: string;
	/** Matches `CURATED` in backend/src/evertold/reactions/emoji.py. Keep the two in step. */
	label: string;
}

export const DEFAULTS: readonly DefaultReaction[] = [
	{ emoji: '❤️', label: 'a heart' },
	{ emoji: '🫂', label: 'a hug' },
	{ emoji: '😊', label: 'a smile' },
	{ emoji: '😮', label: 'a surprised face' },
	{ emoji: '👏', label: 'applause' }
];

/** The "More…" grid. Warm-leaning, no faces that read as criticism. */
export const PALETTE: readonly string[] = [
	'🥹',
	'😂',
	'🥰',
	'😍',
	'🤗',
	'😇',
	'🙏',
	'👍',
	'🎉',
	'🎂',
	'🌸',
	'🌻',
	'🌈',
	'☀️',
	'⭐',
	'✨',
	'🕊️',
	'🍀',
	'🏡',
	'🚲',
	'🚗',
	'✈️',
	'⛵',
	'🚂',
	'📻',
	'📷',
	'📖',
	'✏️',
	'🎵',
	'🎸',
	'🎨',
	'⚽',
	'🐕',
	'🐈',
	'🐎',
	'🦋',
	'🐝',
	'🌊',
	'⛰️',
	'🔥',
	'🍞',
	'☕',
	'🍰',
	'🍎',
	'🎁',
	'💐',
	'💌',
	'🧶'
];
