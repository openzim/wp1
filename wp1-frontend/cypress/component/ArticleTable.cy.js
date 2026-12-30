import { createMemoryHistory, createRouter } from 'vue-router';

import ArticleTable from '../../src/components/ArticleTable.vue';

const BASE_ARTICLE = {
  article: 'Albert Einstein',
  article_history_link:
    'https://en.wikipedia.org/w/index.php?title=Albert_Einstein&action=history',
  article_link: 'https://en.wikipedia.org/wiki/Albert_Einstein',
  article_talk: 'Talk:Albert Einstein',
  article_talk_link: 'https://en.wikipedia.org/wiki/Talk:Albert_Einstein',
  importance: 'Top-Class',
  importance_updated: '2020-01-01T00:00:00',
  project: 'Alien',
  quality: 'GA-Class',
  quality_updated: '2020-01-01T00:00:00',
};

const makeRouter = () =>
  createRouter({
    history: createMemoryHistory(),
    routes: [
      { path: '/', component: { render: () => null } },
      { path: '/compare/:a?/:b?', component: { render: () => null } },
      { path: '/selections/new', component: { render: () => null } },
    ],
  });

const makePairedArticles = (articleA, articleB) => ({
  articles: [[articleA, articleB]],
  pagination: {
    display: { start: 1, end: 1, num_rows: 100 },
    page: 1,
    total: 1,
    total_pages: 1,
  },
});

const mountArticleTable = (props = {}) => {
  const router = makeRouter();
  cy.wrap(router.push('/compare/Alien/Biography'));
  return cy.mount(ArticleTable, {
    props: {
      projectId: 'Alien',
      projectIdB: 'Biography',
      hideRatingSelect: true,
      ...props,
    },
    global: { plugins: [router] },
  });
};

describe('<ArticleTable />', () => {
  it('renders Project B rating classes missing from Project A', () => {
    cy.intercept('GET', '**/v1/projects/Alien/articles?projectB=Biography*', {
      body: makePairedArticles(BASE_ARTICLE, {
        ...BASE_ARTICLE,
        project: 'Biography',
        importance: 'Core biography articles',
        quality: 'Category-Class',
      }),
    }).as('compareArticles');

    cy.intercept('GET', '**/v1/projects/Alien/category_links', {
      body: {
        'Top-Class': { href: 'https://en.wikipedia.org/wiki/Top', text: 'Top' },
        'GA-Class': { href: 'https://en.wikipedia.org/wiki/GA', text: 'GA' },
      },
    }).as('linksA');

    cy.intercept('GET', '**/v1/projects/Biography/category_links', {
      body: {
        'Core biography articles': {
          href: 'https://en.wikipedia.org/wiki/Core',
          text: 'Core biography articles',
        },
        'Category-Class': {
          href: 'https://en.wikipedia.org/wiki/Category',
          text: 'Category',
        },
      },
    }).as('linksB');

    mountArticleTable();
    cy.wait(['@compareArticles', '@linksA', '@linksB']);

    cy.get('tbody tr').eq(0).find('td').as('cells');
    cy.get('@cells').eq(3).should('contain.text', 'Top');
    cy.get('@cells').eq(4).should('contain.text', 'GA');
    cy.get('@cells').eq(6).should('contain.text', 'Core biography articles');
    cy.get('@cells')
      .eq(7)
      .should('contain.text', 'Category')
      .and('have.class', 'Category');
  });

  it('clears previous Project B classes when the category links lookup fails', () => {
    const paired = makePairedArticles(BASE_ARTICLE, {
      ...BASE_ARTICLE,
      project: 'Biography',
      importance: 'Core biography articles',
      quality: 'GA-Class',
    });

    cy.intercept('GET', '**/v1/projects/Alien/articles?projectB=*', {
      body: paired,
    }).as('compareArticles');

    cy.intercept('GET', '**/v1/projects/Alien/category_links', {
      body: {
        'Top-Class': { href: 'https://en.wikipedia.org/wiki/Top', text: 'Top' },
        'GA-Class': { href: 'https://en.wikipedia.org/wiki/GA', text: 'GA' },
      },
    }).as('linksA');

    cy.intercept('GET', '**/v1/projects/Biography/category_links', {
      body: {
        'Core biography articles': {
          href: 'https://en.wikipedia.org/wiki/Core',
          text: 'Core biography articles',
        },
        'GA-Class': { href: 'https://en.wikipedia.org/wiki/GA', text: 'GA' },
      },
    }).as('bioLinks');

    cy.intercept('GET', '**/v1/projects/BrokenProject/category_links', {
      statusCode: 404,
      body: { error: 'Not found' },
    }).as('brokenLinks');

    mountArticleTable().then(({ wrapper }) => {
      cy.wait(['@compareArticles', '@linksA', '@bioLinks']);
      cy.get('tbody tr')
        .eq(0)
        .find('td')
        .eq(6)
        .should('contain.text', 'Core biography articles');
      cy.then(() => wrapper.setProps({ projectIdB: 'BrokenProject' }));
    });

    cy.wait(['@compareArticles', '@linksA', '@brokenLinks']);
    cy.get('tbody tr')
      .eq(0)
      .find('td')
      .eq(6)
      .should(($td) => expect($td.text().trim()).to.eq(''));
  });

  it('ignores stale Project B category link responses when switching projects quickly', () => {
    const pairedSlow = makePairedArticles(BASE_ARTICLE, {
      ...BASE_ARTICLE,
      project: 'SlowProject',
      importance: 'Special-Class',
      quality: 'GA-Class',
    });

    const pairedFast = makePairedArticles(BASE_ARTICLE, {
      ...BASE_ARTICLE,
      project: 'FastProject',
      importance: 'Special-Class',
      quality: 'GA-Class',
    });

    const alienLinks = {
      'Top-Class': { href: 'https://en.wikipedia.org/wiki/Top', text: 'Top' },
      'GA-Class': { href: 'https://en.wikipedia.org/wiki/GA', text: 'GA' },
    };

    const pairedInitial = makePairedArticles(BASE_ARTICLE, {
      ...BASE_ARTICLE,
      project: 'Alien',
      importance: 'Top-Class',
      quality: 'GA-Class',
    });

    const slowLinks = {
      'Special-Class': {
        href: 'https://en.wikipedia.org/wiki/Special',
        text: 'Stale Label',
      },
      'GA-Class': { href: 'https://en.wikipedia.org/wiki/GA', text: 'GA' },
    };

    const fastLinks = {
      'Special-Class': {
        href: 'https://en.wikipedia.org/wiki/Special',
        text: 'Fast Label',
      },
      'GA-Class': { href: 'https://en.wikipedia.org/wiki/GA', text: 'GA' },
    };

    cy.intercept('GET', '**/v1/projects/Alien/articles?projectB=Alien*', {
      body: pairedInitial,
    }).as('initialArticles');

    cy.intercept('GET', '**/v1/projects/Alien/category_links', {
      body: alienLinks,
    }).as('alienLinks');

    let releaseSlowBody;
    let markSlowBodyRequested;
    const slowBodyRequested = new Promise((resolve) => {
      markSlowBodyRequested = resolve;
    });

    mountArticleTable({ projectIdB: 'Alien' }).then(({ wrapper }) => {
      cy.wait(['@initialArticles', '@alienLinks']);
      cy.window().then((win) => {
        cy.stub(win, 'fetch').callsFake((url) => {
          const target = String(url);
          if (
            target.includes('/projects/Alien/articles?projectB=SlowProject')
          ) {
            return Promise.resolve({
              ok: true,
              json: () => Promise.resolve(pairedSlow),
            });
          }
          if (target.includes('/projects/Alien/articles')) {
            return Promise.resolve({
              ok: true,
              json: () => Promise.resolve(pairedFast),
            });
          }
          if (target.includes('/projects/SlowProject/category_links')) {
            return Promise.resolve({
              ok: true,
              json: () => {
                markSlowBodyRequested();
                return new Promise((resolve) => {
                  releaseSlowBody = () => resolve(slowLinks);
                });
              },
            });
          }
          if (target.includes('/projects/FastProject/category_links')) {
            return Promise.resolve({
              ok: true,
              json: () => Promise.resolve(fastLinks),
            });
          }
          return Promise.resolve({
            ok: true,
            json: () => Promise.resolve(alienLinks),
          });
        });
      });

      cy.then(() => wrapper.setProps({ projectIdB: 'SlowProject' }));
      cy.wrap(slowBodyRequested);
      cy.then(() => wrapper.setProps({ projectIdB: 'FastProject' }));
    });

    cy.get('tbody tr')
      .eq(0)
      .find('td')
      .eq(6)
      .should('contain.text', 'Fast Label');

    cy.then(() => {
      releaseSlowBody();
      return new Cypress.Promise((resolve) => setTimeout(resolve, 0));
    });

    cy.get('tbody tr')
      .eq(0)
      .find('td')
      .eq(6)
      .should('contain.text', 'Fast Label')
      .and('not.contain.text', 'Stale Label');
  });
});
