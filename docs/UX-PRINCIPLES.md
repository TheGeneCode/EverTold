# Elder-first UX principles (binding)

These rules bind all UI work; `docs/UX-AUDIT.md` audits the app against them. Research basis in
`docs/RESEARCH.md` §6. When developer convenience conflicts with any rule here, the rule wins.

## Type & vision

1. Base body text **18–20px**, line-height ≥1.5; an **XL text toggle** (~22–24px) lives in
   plain sight in settings, not buried. Respect OS/system font scaling — never lock font size.
2. Contrast meets WCAG AA everywhere; AAA for body text where feasible. Never gray-on-gray
   hint text for anything that matters.
3. No text over images, no thin font weights, no all-caps body copy.

## Motor

4. Touch targets ≥**48px**; primary actions ≥**56px** and full-width on phones. Generous
   spacing between adjacent tappables (tremor/arthritis tolerance).
5. No hover-only affordances, no long-press-only actions, no drag-and-drop requirements,
   no double-tap semantics. Everything reachable by single deliberate taps.
   Hover and press styling may decorate a control, never reveal one.
6. Scrolling is vertical only; no carousels or swipe-to-act on elder-facing screens.

## Cognitive load

7. **One primary action per screen.** The Journaler home screen is essentially: today's
   question + one big "Answer" button (+ "different question").
8. Persistent **bottom tab bar** (3 tabs for Journalers: Home / Write / My Journal). Never
   hamburger menus for primary navigation. Labels are words (with icons), not icons alone.
9. Plain, warm language. No jargon: "your family can read this" not "shared with audience";
   "question" not "prompt" in elder-facing copy (code keeps glossary terms).
10. Consistent placement: same button, same place, every screen. No layout that reflows
    controls between visits. Nothing moves under a finger either: content that arrives by itself
    waits for the lift (`holdDuringPress`, `frontend/src/lib/shell/pressHold.svelte.ts`).

## Trust & forgiveness

11. **Autosave everything.** No unsaved-changes modal may exist. Drafts persist across
    crashes, restarts, offline, and navigation.
12. Undo instead of confirm where possible. Nothing elder-facing is destructive; delete =
    trash (restorable 30 days), and even that lives one level down, never beside Save.
13. Loud, warm success feedback: "Saved. Your family can read this now." Quiet failure
    handling: offline is a status chip, never an error dialog.
    Anything that is not instant says so on the control that was tapped: its words change, and a
    spinner joins them where motion is allowed.
14. Error copy is kind, plain, and actionable, and always offers a way out — including the
    configurable footer: **"Need help? Call ⟨Steward⟩"** (tel: link).
15. **No session expiry on elder devices.** No re-login, no timeout screens, no password
    prompts ever after claim.

## Flows

16. Elder onboarding after claim-link tap is ≤2 screens before they can write.
17. Answering the daily question: tap notification/home → big question → big text box →
    Save. Zero decisions required (standing audience applies); one optional visible
    override ("Keep this private").
18. Empty states teach: a journal with no entries shows the first question, not a blank list.
19. Every list is forgiving of size: 0 items, 1 item, 500 items all look intentional.

## Accessibility formalities

20. Full keyboard operability; visible focus rings; semantic landmarks/headings; labels on
    every input; `prefers-reduced-motion` respected (animations are decorative only).
21. Playwright runs an axe-core pass on core screens; regressions fail CI.
22. Viewer screens follow the same rules — siblings and spouses of the Journaler are often
    elderly too. The Steward admin area may be denser, but inherits type/contrast rules.
