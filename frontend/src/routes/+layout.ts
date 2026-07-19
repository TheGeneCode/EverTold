// Evertold ships as a static SPA: no server-side rendering, no prerendering. With
// prerendering fully off, adapter-static's index.html fallback owns every route, which
// keeps the FastAPI static-serving fallback trivial.
export const ssr = false;
export const prerender = false;
