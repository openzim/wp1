/// <reference types="Cypress" />

describe('importing a Wikipedia Reading List', () => {
  const lists = [
    { id: 7, name: 'default', is_default: true, size: 1 },
    { id: 8, name: 'Birds', is_default: false, size: 3 },
  ];

  beforeEach(() => {
    cy.intercept('v1/oauth/identify', { fixture: 'identity.json' }).as('login');
    cy.intercept('GET', 'v1/reading-lists/8/articles?project=*', {
      body: { articles: ['Bald_eagle', 'Café', 'Osprey'], skipped: 2 },
    }).as('articles');
  });

  describe('into a new selection', () => {
    beforeEach(() => {
      cy.visit('/#/selections/new');
      cy.wait('@login');
    });

    it('adds the missing articles and keeps the existing text', () => {
      cy.intercept('GET', 'v1/reading-lists/', { body: { lists } });
      cy.get('#articles').type('# My birds\nBald eagle\n');
      cy.get('#toggleReadingLists').click();
      cy.get('#reading-list-select').select('Birds (3)');
      cy.get('#importReadingList').click();
      cy.wait('@articles')
        .its('request.url')
        .should('contain', 'project=en.wikipedia.org');
      cy.get('#articles').should(
        'have.value',
        '# My birds\nBald eagle\nCafé\nOsprey'
      );
      cy.get('#reading-list-message').should(
        'contain.text',
        'Added 2 of 3. Skipped 2 not on en.wikipedia.org.'
      );
    });

    it('says so when there are no lists', () => {
      cy.intercept('GET', 'v1/reading-lists/', { body: { lists: [] } });
      cy.get('#toggleReadingLists').click();
      cy.contains("You don't have any Reading Lists");
      cy.get('#importReadingList').should('not.exist');
    });

    it('offers to sign in again when WP1 has no access', () => {
      cy.intercept('GET', 'v1/reading-lists/', { statusCode: 403, body: {} });
      cy.intercept('POST', 'v1/oauth/logout', { body: {} }).as('logout');
      cy.intercept('GET', 'v1/oauth/initiate*', { body: 'ok' }).as('initiate');
      cy.get('#toggleReadingLists').click();
      cy.get('#reauthorize').click();
      cy.wait('@logout');
      cy.wait('@initiate')
        .its('request.url')
        .should('contain', 'next=selections%2Fnew');
    });

    it('reports a failure', () => {
      cy.intercept('GET', 'v1/reading-lists/', { statusCode: 502, body: {} });
      cy.get('#toggleReadingLists').click();
      cy.contains('Could not load your Reading Lists');
    });
  });

  it('works when editing a selection', () => {
    cy.intercept('v1/selection/lists', { fixture: 'list_data.json' });
    cy.intercept('GET', 'v1/builders/1', { fixture: 'simple_builder.json' });
    cy.intercept('GET', 'v1/reading-lists/', { body: { lists } });
    cy.visit('/#/selections/user/1/edit');
    cy.get('#row-list').click();
    cy.get('#toggleReadingLists').click();
    cy.get('#reading-list-select').select('Birds (3)');
    cy.get('#importReadingList').click();
    cy.wait('@articles')
      .its('request.url')
      .should('contain', 'project=en.wiktionary.org');
    cy.get('#edit-list').invoke('val').should('contain', 'Osprey');
  });
});
