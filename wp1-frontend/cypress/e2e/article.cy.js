/// <reference types="Cypress" />

describe('the article page', () => {
  beforeEach(() => {
    cy.intercept('v1/projects/Alien', { fixture: 'project_alien.json' });
    cy.intercept('v1/projects/Alien/articles', {
      fixture: 'articles_alien.json',
    });
  });

  it('filters by article name', () => {
    cy.visit('/#/project/Alien/articles');
    cy.intercept('v1/projects/Alien/articles?articlePattern=Predator', {
      fixture: 'articles_alien_predator.json',
    }).as('predatorArticles');

    cy.get('#updateName').type('Predator');
    cy.get('#updateRating').click();

    // Don't continue until the table has been updated.
    cy.wait('@predatorArticles');
    cy.get('tr').contains('Prometheus').should('not.exist');

    cy.get('table')
      .find('tbody tr')
      .each(($el) => {
        cy.wrap($el).should('contain.text', 'Predator');
      });
  });

  it('commits the name filter on Enter', () => {
    cy.visit('/#/project/Alien/articles');
    cy.intercept('v1/projects/Alien/articles?articlePattern=Predator', {
      fixture: 'articles_alien_predator.json',
    }).as('predatorArticles');

    cy.get('#updateName').type('Predator{enter}');

    cy.wait('@predatorArticles');
    cy.get('tr').contains('Prometheus').should('not.exist');
  });

  it('links to a TSV download of the full filtered list', () => {
    cy.visit('/#/project/Alien/articles');
    cy.intercept('v1/projects/Alien/articles?quality=B-Class', {
      fixture: 'articles_alien_top_b.json',
    }).as('BArticles');

    cy.get('#qualitySelect').select('B');
    cy.get('#updateRating').click();
    cy.wait('@BArticles');

    cy.contains('a', 'Download all results as TSV')
      .should('have.attr', 'href')
      .and(
        'match',
        /\/v1\/projects\/Alien\/articles\?quality=B-Class&format=tsv$/
      );
  });

  it('links to a new selection with the current filters', () => {
    cy.visit('/#/project/Alien/articles');
    cy.intercept('v1/projects/Alien/articles?quality=B-Class', {
      fixture: 'articles_alien_top_b.json',
    }).as('BArticles');

    cy.get('#qualitySelect').select('B');
    cy.get('#updateRating').click();
    cy.wait('@BArticles');

    cy.get('#save-as-selection')
      .should('have.attr', 'href')
      .and(
        'match',
        /#\/selections\/new\?source=wikiproject_query&wikiproject=Alien&quality=B-Class&name=Alien(%20|\+)B-Class$/
      );
  });

  it('displays article on wikipedia', () => {
    // Serve a minimal stand-in for the Wikipedia article page, echoing the
    // requested title, so the test doesn't depend on wikipedia.org.
    cy.intercept('https://en.wikipedia.org/w/index.php*', (req) => {
      const title = new URL(req.url).searchParams.get('title');
      req.reply(
        `<html><body><h1 id="firstHeading">${title}</h1></body></html>`
      );
    });

    cy.visit('/#/project/Alien/articles');

    cy.get('tbody tr')
      .eq(0)
      .find('td')
      .find('a')
      .eq(0)
      .invoke('text')
      .then(($text) => {
        cy.get('tbody tr').eq(0).find('td').find('a').eq(0).click();
        cy.get('#firstHeading').should('contain.text', $text);
      });
  });

  describe('custom pagination', () => {
    it('shows 50 rows in article-table', () => {
      cy.visit('/#/project/Alien/articles');
      cy.intercept('/v1/projects/Alien/articles?page=2&numRows=50', {
        fixture: 'articles_alien_page2.json',
      }).as('Pagination');

      cy.get('#row-input').clear().type('50');

      cy.get('#page-input').clear().type('2');

      cy.get('#updateRating').click();

      cy.wait('@Pagination');
      cy.get('tr').contains('Prometheus').should('not.exist');

      cy.get('tbody tr').eq(0).find('td').eq(0).should('have.text', '51');

      cy.get('tbody tr').should('have.length', 50);
    });

    it('blocks the commit on invalid pagination values', () => {
      cy.visit('/#/project/Alien/articles');

      cy.get('#row-input').clear().type('9999');
      cy.get('#updateRating').click();

      cy.url().should('not.include', 'numRows=9999');
    });

    it('resets to page 1 when changing filters on page 2+', () => {
      cy.intercept('v1/projects/Alien/articles?page=2', {
        fixture: 'articles_alien.json',
      }).as('page2');
      cy.intercept('v1/projects/Alien/articles?quality=B-Class', {
        fixture: 'articles_alien_top_b.json',
      }).as('bArticles');

      cy.visit('/#/project/Alien/articles?page=2');
      cy.wait('@page2');

      cy.get('#qualitySelect').select('B');
      cy.get('#updateRating').click();

      cy.wait('@bArticles');
      cy.url().should('include', 'quality=B-Class');
      cy.url().should('not.include', 'page=2');
      cy.get('#page-input').should('have.value', '1');
    });

    it('keeps an explicit page change when updating filters together with page', () => {
      cy.intercept('v1/projects/Alien/articles?page=2', {
        fixture: 'articles_alien.json',
      }).as('page2');
      cy.intercept('v1/projects/Alien/articles?quality=B-Class&page=3', {
        fixture: 'articles_alien_top_b.json',
      }).as('bArticlesPage3');

      cy.visit('/#/project/Alien/articles?page=2');
      cy.wait('@page2');

      cy.get('#qualitySelect').select('B');
      cy.get('#page-input').clear().type('3');
      cy.get('#updateRating').click();

      cy.wait('@bArticlesPage3');
      cy.url().should('include', 'quality=B-Class');
      cy.url().should('include', 'page=3');
    });

    it('shows a Go to page 1 button when an out-of-range page has no rows', () => {
      cy.intercept('v1/projects/Alien/articles?quality=B-Class&page=99', {
        body: {
          articles: [],
          pagination: {
            display: { start: 1, end: 0, num_rows: 100 },
            page: '99',
            total: 2,
            total_pages: 1,
          },
        },
      }).as('outOfRange');
      cy.intercept('v1/projects/Alien/articles?quality=B-Class', {
        fixture: 'articles_alien_top_b.json',
      }).as('page1');

      cy.visit('/#/project/Alien/articles?quality=B-Class&page=99');
      cy.wait('@outOfRange');

      cy.contains('No results on page 99 (2 total across 1 page).');
      cy.get('#goToFirstPage').click();

      cy.wait('@page1');
      cy.url().should('include', 'quality=B-Class');
      cy.url().should('not.include', 'page=99');
      cy.get('tbody tr').should('have.length.gt', 0);
    });
  });

  describe('Select Quality/Importance', () => {
    it('displays articles with selected quality and importance', () => {
      cy.visit('/#/project/Alien/articles');
      cy.intercept(
        'v1/projects/Alien/articles?importance=Top-Class&quality=B-Class',
        { fixture: 'articles_alien_top_b.json' }
      ).as('TopBArticles');

      cy.get('#qualitySelect').select('B');

      cy.get('#importanceSelect').select('Top');

      cy.get('#updateRating').click();

      cy.wait('@TopBArticles');

      cy.get('tr').contains('Prometheus').should('not.exist');

      cy.get('table')
        .find('tbody tr')
        .each(($el) => {
          cy.wrap($el).should('contain.text', 'Top');
          cy.wrap($el).should('contain.text', 'B');
        });
    });

    it('opens a random article with selected quality and importance', () => {
      cy.visit('/#/project/Alien/articles');

      cy.intercept(
        'GET',
        'v1/projects/Alien/articles/random?quality=B-Class&importance=Top-Class',
        {
          statusCode: 200,
          body: JSON.stringify(
            'https://en.wikipedia.org/w/index.php?title=Predator%20%28film%29'
          ),
        }
      ).as('RandomTopBArticle');

      cy.window().then((win) => {
        cy.stub(win, 'open').as('windowOpen');
      });

      cy.get('#qualitySelect').select('B');

      cy.get('#importanceSelect').select('Top');

      cy.get('#randomArticle').click();

      cy.wait('@RandomTopBArticle').then((interception) => {
        const randomArticleLink = JSON.parse(interception.response.body);

        cy.get('@windowOpen').should('be.calledWith', randomArticleLink);
      });
    });
  });

  it('renders rows safely when rating timestamps are null', () => {
    cy.fixture('articles_alien_top_fa.json').then((data) => {
      cy.intercept('v1/projects/Alien/articles', {
        ...data,
        articles: [
          {
            ...data.articles[0],
            importance_updated: null,
            quality_updated: null,
          },
          data.articles[1],
        ],
      }).as('nullTsArticles');
    });

    cy.visit('/#/project/Alien/articles');
    cy.wait('@nullTsArticles');

    cy.get('tbody tr').should('have.length', 2);
    cy.get('tbody tr')
      .eq(0)
      .within(() => {
        cy.contains('Alien vs. Predator (film)').should('be.visible');
        cy.get('td').eq(4).should('have.text', '—');
        cy.get('td').eq(6).should('have.text', '—');
        cy.get('a[href*="timestamp=null"]').should('not.exist');
      });
    cy.get('tbody tr')
      .eq(1)
      .within(() => {
        cy.get('td').eq(4).should('contain.text', '2015-11-27');
        cy.get('td').eq(6).should('contain.text', '2013-06-12');
      });
  });

  it('keeps the newest filter results when an earlier request resolves later', () => {
    cy.fixture('articles_alien_top_fa.json').then((faData) => {
      cy.intercept('v1/projects/Alien/articles?quality=FA-Class', {
        delay: 1000,
        body: faData,
      }).as('staleFA');
    });
    cy.fixture('articles_alien_top_b.json').then((bData) => {
      cy.intercept('v1/projects/Alien/articles?quality=B-Class', {
        body: bData,
      }).as('fastB');
    });

    cy.visit('/#/project/Alien/articles');

    // Fire a slow FA-Class request, then immediately switch to a fast B-Class request.
    cy.get('#qualitySelect').select('FA');
    cy.get('#updateRating').click();

    cy.window().then((win) => {
      win.location.hash = '#/project/Alien/articles?quality=B-Class';
    });

    cy.wait('@fastB');
    cy.contains('Alien: Covenant').should('be.visible');

    // Wait past the stale FA-Class response delay and verify B-Class rows stay shown.
    cy.wait(1200);
    cy.contains('Alien: Covenant').should('be.visible');
    cy.contains('Prometheus (2012 film)').should('not.exist');
  });
});
