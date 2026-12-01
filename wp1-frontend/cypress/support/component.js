// Loaded before every component spec (see `component` in cypress.config.js).

import './commands';

// Pull in the app's Tailwind build so mounted components render with the
// same classes (and visibility rules) as in the app.
import '../../src/tailwind.css';

import { mount } from 'cypress/vue';

Cypress.Commands.add('mount', mount);
