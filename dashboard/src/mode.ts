/** True only under `npm run dev:sample`; a production build turns this into `false`. */
export const SAMPLE = import.meta.env.DEV && import.meta.env.VITE_SAMPLE_DATA === "1";
