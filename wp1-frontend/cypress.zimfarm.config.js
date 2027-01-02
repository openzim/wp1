const { defineConfig } = require('cypress');

module.exports = defineConfig({
  allowCypressEnv: false,
  e2e: {
    baseUrl: 'http://localhost:5173',
    specPattern: 'cypress/zimfarm/*.cy.js',
    supportFile: false,
  },
});
