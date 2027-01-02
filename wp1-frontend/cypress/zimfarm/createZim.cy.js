/// <reference types="Cypress" />

const api = 'http://localhost:5000/v1';
const titles = ['Eiffel_Tower', 'Statue_of_Liberty'];

function waitForSelection(builder, attempts = 60) {
  return cy
    .request({
      url: `${builder}/selection/latest/article_count`,
      failOnStatusCode: false,
    })
    .then(({ status, body }) => {
      if (status === 404 && attempts > 0) {
        cy.wait(2000);
        return waitForSelection(builder, attempts - 1);
      }
      expect(status, 'materialized selection').to.equal(200);
      expect(body.selection.article_count).to.equal(titles.length);
    });
}

function waitForZim(polls = 40) {
  // Observe the page's own 30-second polling so a broken UI also fails the test.
  return cy
    .wait('@status', { requestTimeout: 60000, responseTimeout: 60000 })
    .then(({ response }) => {
      expect(response.statusCode).to.equal(200);
      const { status, error_url } = response.body;
      if (status === 'FILE_READY') return;
      expect(status, error_url || 'ZIM status').to.equal('REQUESTED');
      expect(polls, 'remaining ZIM status polls').to.be.greaterThan(0);
      cy.get('button#download').should('be.disabled');
      return waitForZim(polls - 1);
    });
}

it('creates and downloads a ZIM through the local Zimfarm', () => {
  cy.request({ url: `${api}/oauth/initiate`, followRedirect: false });
  cy.request(`${api}/oauth/identify`)
    .its('body.username')
    .should('eq', 'dev_user');

  const name = `Landmarks ${Date.now()}`;
  cy.request({
    method: 'POST',
    url: `${api}/builders/`,
    headers: { Origin: Cypress.config('baseUrl') },
    body: {
      name,
      project: 'en.wikipedia.org',
      model: 'wp1.selection.models.simple',
      params: { list: titles },
    },
  }).then(({ body }) => {
    expect(body.success).to.equal(true);
    const builder = `${api}/builders/${body.id}`;
    waitForSelection(builder);
    cy.intercept('GET', `${builder}/zim/status`).as('status');
    cy.intercept('POST', `${builder}/zim`).as('requestZim');
    cy.visit(`/#/selections/${body.id}/zim`);
    cy.wait('@status').its('response.statusCode').should('eq', 200);
    cy.get('#zimtitle').should('have.value', name);
    cy.get('#desc').type('Two landmarks on English Wikipedia');
    cy.get('#flavour').select('nopic');
    cy.get('#request').click();
    cy.wait('@requestZim').its('response.statusCode').should('eq', 204);
    waitForZim();

    cy.get('a#download')
      .should('be.visible')
      .invoke('attr', 'href')
      .should('eq', `${builder}/zim/latest`)
      .then((url) => cy.request({ url, followRedirect: false }))
      .then(({ status, redirectedToUrl }) => {
        expect(status).to.equal(302);
        const file = new URL(redirectedToUrl);
        expect(file.origin).to.equal('http://minio:9000');
        expect(file.pathname).to.match(/^\/org-kiwix-dev-zims\/.+\.zim$/);
        // MinIO is exposed to the host on the same port as in Compose.
        file.hostname = 'localhost';
        return cy.request({
          url: file.href,
          encoding: 'binary',
          followRedirect: false,
        });
      })
      .then(({ status, body }) => {
        expect(status).to.equal(200);
        expect(body.slice(0, 4)).to.equal('ZIM\x04');
        cy.writeFile('cypress/downloads/landmarks.zim', body, 'binary');
      });
  });
});
