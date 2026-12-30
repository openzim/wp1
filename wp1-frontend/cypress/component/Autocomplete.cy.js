import { createMemoryHistory, createRouter } from 'vue-router';

import Autocomplete from '../../src/components/Autocomplete.vue';

const PROJECTS = [
  { name: 'Alien', last_updated: '20200308220334' },
  { name: 'Alexandra Stan', last_updated: '20200308220330' },
  { name: 'Anguilla', last_updated: '20200308220340' },
  { name: 'Calvinism', last_updated: '20200308220350' },
];

const input = () => cy.get('input.search');
const results = () => cy.get('ul.results li');

// Mounts the component and waits for its project list, so that no fetch is
// still in flight (and caught by the next test's intercept) when a test ends.
// cy.wait only covers the response, so also wait for the component to store it.
const mountAutocomplete = (props = {}, options = {}) => {
  const onSelectProject = cy.spy().as('selectProject');
  cy.mount(Autocomplete, {
    props: { ...props, onSelectProject },
    ...options,
  }).as('mounted');
  cy.wait('@projects');
  return cy.get('@mounted').should(({ wrapper }) => {
    expect(wrapper.vm.projects).to.have.length.greaterThan(0);
  });
};

describe('<Autocomplete />', () => {
  beforeEach(() => {
    cy.intercept('GET', '**/v1/projects/', { body: PROJECTS }).as('projects');
  });

  describe('rendering', () => {
    it('renders the default placeholder, button and accessible name', () => {
      mountAutocomplete();

      input()
        .should('have.attr', 'placeholder', 'Project name')
        .and('have.attr', 'aria-label', 'Project name');
      cy.contains('button', 'Select project').should(
        'have.class',
        'wp1r-btn-primary'
      );
      cy.get('.wp1r-microlabel').should('not.exist');
    });

    it('renders the label, placeholder, button label and variant props', () => {
      mountAutocomplete({
        label: 'Project',
        placeholder: 'Search projects',
        buttonLabel: 'Go',
        buttonVariant: 'secondary',
      });

      cy.get('.wp1r-microlabel').should('have.text', 'Project');
      input()
        .should('have.attr', 'placeholder', 'Search projects')
        .and('have.attr', 'aria-label', 'Project');
      cy.contains('button', 'Go').should('have.class', 'wp1r-btn-secondary');
    });

    it('uses the taller controls for size lg', () => {
      mountAutocomplete({ size: 'lg' });

      input().should('have.class', 'h-[34px]');
      cy.get('button').should('have.class', 'h-[34px]');
    });
  });

  describe('filtering', () => {
    it('fetches the project list once on creation', () => {
      let requests = 0;
      cy.intercept('GET', '**/v1/projects/', (req) => {
        requests += 1;
        req.reply({ body: PROJECTS });
      }).as('projects');
      mountAutocomplete();

      input().type('al');
      results().should('have.length', 3);
      cy.then(() => expect(requests).to.equal(1));
    });

    it('starts with the result list hidden', () => {
      mountAutocomplete();

      cy.get('ul.results').should('not.be.visible');
    });

    it('shows case-insensitive substring matches while typing', () => {
      mountAutocomplete();

      input().type('AL');
      cy.get('ul.results').should('be.visible');
      results()
        .then(($items) => [...$items].map((li) => li.textContent.trim()))
        .should('deep.equal', ['Alien', 'Alexandra Stan', 'Calvinism']);
    });

    it('shows matches for text typed before the project list loads', () => {
      let respond;
      const held = new Promise((resolve) => {
        respond = resolve;
      });
      cy.intercept('GET', '**/v1/projects/', (req) =>
        held.then(() => req.reply({ body: PROJECTS }))
      ).as('projects');
      cy.mount(Autocomplete);

      input().type('al');
      results().should('have.length', 0);
      cy.then(() => respond());

      results().should('have.length', 3).and('be.visible');
    });

    it('hides the list again when the input is cleared', () => {
      mountAutocomplete();

      input().type('ali');
      cy.get('ul.results').should('be.visible');
      input().clear();
      cy.get('ul.results').should('not.be.visible');
      results().should('have.length', 0);
    });
  });

  describe('selecting', () => {
    it('emits the clicked result and fills the input', () => {
      mountAutocomplete();

      input().type('an');
      cy.contains('ul.results li', 'Anguilla').click();

      input().should('have.value', 'Anguilla');
      cy.get('ul.results').should('not.be.visible');
      cy.get('@selectProject').should('have.been.calledOnceWith', 'Anguilla');
    });

    it('completes a single match when the button is clicked', () => {
      mountAutocomplete();

      input().type('calv');
      cy.contains('button', 'Select project').click();

      input().should('have.value', 'Calvinism');
      cy.get('@selectProject').should('have.been.calledOnceWith', 'Calvinism');
    });

    it('keeps the list open when the button matches several projects', () => {
      mountAutocomplete();

      input().type('al');
      cy.contains('button', 'Select project').click();

      input().should('have.value', 'al').and('have.focus');
      results().should('have.length', 3).and('be.visible');
      cy.get('@selectProject').should('not.have.been.called');
    });

    it('emits an exact name that is also part of another name', () => {
      cy.intercept('GET', '**/v1/projects/', {
        body: [...PROJECTS, { name: 'Alien vs. Predator' }],
      }).as('projects');
      mountAutocomplete();

      input().type('Alien');
      results().should('have.length', 2);
      cy.contains('button', 'Select project').click();

      cy.get('@selectProject').should('have.been.calledOnceWith', 'Alien');
    });

    ['', '   ', 'Not a project'].forEach((text) => {
      it(`does not emit when the button is clicked with "${text}"`, () => {
        mountAutocomplete();

        if (text) {
          input().type(text);
        }
        cy.contains('button', 'Select project').click();

        input().should('have.value', text).and('have.focus');
        cy.get('ul.results').should('not.be.visible');
        cy.get('@selectProject').should('not.have.been.called');
      });
    });
  });

  describe('keyboard navigation', () => {
    it('opens the full list and focuses the first result on arrow down', () => {
      mountAutocomplete();

      input().focus().trigger('keyup', { key: 'ArrowDown' });

      cy.get('ul.results').should('be.visible');
      results().should('have.length', PROJECTS.length);
      results().first().should('have.focus');
    });

    it('moves between results and back to the input', () => {
      mountAutocomplete();

      input().type('al').trigger('keyup', { key: 'ArrowDown' });
      results().eq(0).should('have.focus');

      cy.focused().trigger('keyup', { key: 'ArrowDown' });
      results().eq(1).should('have.focus');

      cy.focused().trigger('keyup', { key: 'ArrowUp' });
      results().eq(0).should('have.focus');

      cy.focused().trigger('keyup', { key: 'ArrowUp' });
      input().should('have.focus');
      cy.get('ul.results').should('not.be.visible');
    });

    it('stops at the last result', () => {
      mountAutocomplete();

      input().type('al').trigger('keyup', { key: 'ArrowDown' });
      cy.focused().trigger('keyup', { key: 'ArrowDown' });
      cy.focused().trigger('keyup', { key: 'ArrowDown' });
      results().eq(2).should('have.focus');

      cy.focused().trigger('keyup', { key: 'ArrowDown' });
      results().eq(2).should('have.focus');
    });

    it('selects the focused result on enter', () => {
      mountAutocomplete();

      input().type('al').trigger('keyup', { key: 'ArrowDown' });
      cy.focused().trigger('keyup', { key: 'ArrowDown' });
      cy.focused().trigger('keyup', { key: 'Enter' });

      input().should('have.value', 'Alexandra Stan');
      cy.get('@selectProject').should(
        'have.been.calledOnceWith',
        'Alexandra Stan'
      );
    });
  });

  describe('incomingSearch', () => {
    it('selects a project that matches exactly', () => {
      mountAutocomplete({ incomingSearch: 'Alien' });

      input().should('have.value', 'Alien');
      cy.get('@selectProject').should('have.been.calledOnceWith', 'Alien');
    });

    it('ignores a value that is not a project name', () => {
      mountAutocomplete({ incomingSearch: 'Ali' });

      // Let the created() hook settle before asserting nothing happened.
      input().type('x');
      input().should('have.value', 'x');
      cy.get('@selectProject').should('not.have.been.called');
    });

    it('follows later changes to the prop', () => {
      mountAutocomplete({ incomingSearch: 'Alien' });

      cy.get('@selectProject').should('have.been.calledOnceWith', 'Alien');
      cy.get('@mounted').then(({ wrapper }) =>
        wrapper.setProps({ incomingSearch: 'Anguilla' })
      );

      input().should('have.value', 'Anguilla');
      cy.get('@selectProject').should('have.been.calledWith', 'Anguilla');
    });
  });

  describe('routing', () => {
    const makeRouter = () =>
      createRouter({
        history: createMemoryHistory(),
        routes: ['/', '/compare', '/project/:name'].map((path) => ({
          path,
          component: { render: () => null },
        })),
      });

    ['/', '/compare'].forEach((path) => {
      it(`clears the input when navigating to ${path}`, () => {
        const router = makeRouter();
        cy.wrap(router.push('/project/Alien'));
        mountAutocomplete({}, { global: { plugins: [router] } });

        input().type('Alien');
        cy.then(() => router.push(path));

        input().should('have.value', '');
      });
    });

    it('keeps the input when navigating elsewhere', () => {
      const router = makeRouter();
      cy.wrap(router.push('/'));
      mountAutocomplete({}, { global: { plugins: [router] } });

      input().type('Alien');
      cy.then(() => router.push('/project/Alien'));

      cy.wrap(router)
        .its('currentRoute.value.path')
        .should('eq', '/project/Alien');
      input().should('have.value', 'Alien');
    });
  });
});
