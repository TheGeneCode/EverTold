import { request } from '#lib/api/client.ts';

/** Mirrors `AuthStatusOut` in backend/src/evertold/api/schemas/auth.py. */
export interface AuthStatus {
	setup_complete: boolean;
	signed_in: boolean;
}

/** Mirrors `PersonOut` in backend/src/evertold/api/schemas/auth.py. */
export interface Person {
	id: string;
	display_name: string;
	is_steward: boolean;
	email: string | null;
	phone: string | null;
	/** Which app they open first when they hold more than one role. `null` = work it out. */
	default_surface: 'admin' | 'journal' | 'feed' | null;
}

/** Mirrors `ClaimOut` in backend/src/evertold/api/schemas/auth.py. */
export interface ClaimResult {
	role: 'steward' | 'journaler' | 'viewer';
	person_name: string;
	journal_title: string;
	journaler_name: string | null;
	steward_name: string;
	/** Whether this browser was already signed in as this person before the link was redeemed. */
	returning: boolean;
}

/** Mirrors `ClaimUnusableOut` — the one body a failed claim ever returns. */
export interface ClaimUnusable {
	steward_name: string;
}

export function fetchAuthStatus(fetchFn?: typeof fetch): Promise<AuthStatus> {
	return request<AuthStatus>('/auth/status', { fetchFn });
}

export function bootstrap(input: {
	setup_code: string;
	display_name: string;
	password: string;
	email?: string;
}): Promise<Person> {
	return request<Person>('/auth/bootstrap', { method: 'POST', body: input });
}

export function login(input: { display_name: string; password: string }): Promise<Person> {
	return request<Person>('/auth/login', { method: 'POST', body: input });
}

export function logout(): Promise<void> {
	return request<void>('/auth/logout', { method: 'POST' });
}

export function claim(token: string): Promise<ClaimResult> {
	return request<ClaimResult>('/auth/claim', { method: 'POST', body: { token } });
}

/**
 * The Viewer's optional email capture on the claim page — also the Steward's own address,
 * which needs their password (`currentPassword`).
 */
export function saveMyEmail(email: string | null, currentPassword?: string): Promise<Person> {
	return request<Person>('/auth/me', {
		method: 'PATCH',
		body: { email, ...(currentPassword ? { current_password: currentPassword } : {}) }
	});
}

export function forgotPassword(display_name: string): Promise<void> {
	return request<void>('/auth/forgot', { method: 'POST', body: { display_name } });
}

export function resetPassword(input: { token: string; password: string }): Promise<Person> {
	return request<Person>('/auth/reset', { method: 'POST', body: input });
}

/** Mirrors `HelpContactOut` — what the elder-facing help footer renders. */
export interface HelpContact {
	steward_name: string;
	phone: string | null;
}

export function fetchMe(fetchFn?: typeof fetch): Promise<Person> {
	return request<Person>('/auth/me', { fetchFn });
}

export function fetchHelpContact(fetchFn?: typeof fetch): Promise<HelpContact> {
	return request<HelpContact>('/auth/help-contact', { fetchFn });
}
