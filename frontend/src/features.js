// School builds are the default. The server independently gates predictions.
export const showModels = import.meta.env.DEV || import.meta.env.VITE_SHOW_DEMO === 'true';
