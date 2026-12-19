const backend = process.env.PHOENIX_DEV_BACKEND || 'http://127.0.0.1:8000'

export default {
  server: {
    // Preserve Vite's /api.js module while forwarding only backend routes.
    proxy: { '/api/': backend, '/proof/': backend, '/v5': backend, '/v6': backend },
  },
}
