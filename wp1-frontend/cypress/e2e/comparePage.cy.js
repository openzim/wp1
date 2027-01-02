/// <reference types="Cypress" />

describe('the compare projects page', () => {
  beforeEach(() => {
    // ArticleTable renders paired rows (row[0]/row[1]) when projectIdB is
    // set, so the flat single-project fixture is reshaped into pairs here
    // rather than stubbed as-is.
    cy.fixture('articles_alien_predator.json').then((articles) => {
      cy.intercept('v1/projects/Alien/articles?projectB=Aesthetics*', {
        ...articles,
        articles: articles.articles.map((article) => [article, article]),
      }).as('compareArticles');
    });
  });

  describe('with no URL parameters', () => {
    beforeEach(() => {
      cy.visit('/#/compare');
    });

    it('successfully loads', () => {});

    it('shows two autocompletes and a disabled compare button', () => {
      cy.get('input.search').should('have.length', 2);
      cy.contains('button', 'Compare').should('have.attr', 'disabled');
    });

    it('enables compare after selecting two projects', () => {
      cy.get('input.search').eq(0).type('Alien');
      cy.get('.results:visible .result').first().click();
      cy.get('input.search').eq(1).type('Aesthetics');
      cy.get('.results:visible .result').first().click();
      cy.contains('button', 'Compare').should('not.have.attr', 'disabled');
    });

    it('navigates and renders the table on compare click', () => {
      cy.get('input.search').eq(0).type('Alien');
      cy.get('.results:visible .result').first().click();
      cy.get('input.search').eq(1).type('Aesthetics');
      cy.get('.results:visible .result').first().click();
      cy.contains('button', 'Compare').click();
      cy.url().should('include', '/#/compare/Alien/Aesthetics');
      cy.wait('@compareArticles');
      cy.contains('Alien vs. Predator (film)');
    });
  });

  describe('with projects in the URL', () => {
    beforeEach(() => {
      cy.visit('/#/compare/Alien/Aesthetics');
    });

    it('prefills both autocompletes', () => {
      cy.get('input.search').eq(0).should('have.value', 'Alien');
      cy.get('input.search').eq(1).should('have.value', 'Aesthetics');
    });

    it('renders the comparison table without a compare button', () => {
      cy.wait('@compareArticles');
      cy.contains('button', 'Compare').should('not.exist');
      cy.contains('Alien vs. Predator (film)');
    });

    it('labels quality and importance filter dropdowns for accessibility', () => {
      cy.get('label[for="project-a-quality"]').should(
        'contain.text',
        'Quality'
      );
      cy.get('#project-a-quality').should(
        'have.attr',
        'aria-label',
        'Project A Quality'
      );
      cy.get('label[for="project-a-importance"]').should(
        'contain.text',
        'Importance'
      );
      cy.get('#project-a-importance').should(
        'have.attr',
        'aria-label',
        'Project A Importance'
      );

      cy.get('label[for="project-b-quality"]').should(
        'contain.text',
        'Quality'
      );
      cy.get('#project-b-quality').should(
        'have.attr',
        'aria-label',
        'Project B Quality'
      );
      cy.get('label[for="project-b-importance"]').should(
        'contain.text',
        'Importance'
      );
      cy.get('#project-b-importance').should(
        'have.attr',
        'aria-label',
        'Project B Importance'
      );
    });
  });

  describe('updating projects after comparing', () => {
    it('updates the URL when changing Project A while preserving filters and resetting page', () => {
      cy.fixture('articles_alien_predator.json').then((articles) => {
        cy.intercept('v1/projects/Alien/articles?*projectB=Aesthetics*', {
          ...articles,
          articles: articles.articles.map((article) => [article, article]),
        }).as('compareAlienAestheticsFiltered');
        cy.intercept('v1/projects/Water/articles?*projectB=Aesthetics*', {
          ...articles,
          articles: articles.articles.map((article) => [article, article]),
        }).as('compareWaterAesthetics');
      });

      cy.visit('/#/compare/Alien/Aesthetics?quality=FA-Class&page=2');
      cy.wait('@compareAlienAestheticsFiltered');

      cy.get('input.search').eq(0).clear().type('Water');
      cy.contains('.results:visible .result', /^Water$/).click();

      cy.url().should('include', '/#/compare/Water/Aesthetics');
      cy.url().should('include', 'quality=FA-Class');
      cy.url().should('not.include', 'page=2');
      cy.wait('@compareWaterAesthetics');
    });
    it('updates the URL when changing Project B after clicking Compare', () => {
      cy.fixture('articles_alien_predator.json').then((articles) => {
        cy.intercept('v1/projects/Alien/articles?projectB=Water*', {
          ...articles,
          articles: articles.articles.map((article) => [article, article]),
        }).as('compareAlienWater');
      });

      cy.intercept('v1/projects/', { fixture: 'projects.json' }).as('projects');
      cy.visit('/#/compare');
      cy.wait(['@projects', '@projects']);
      cy.get('input.search').eq(0).type('Alien');
      cy.get('.results:visible .result').first().click();
      cy.get('input.search').eq(1).type('Aesthetics');
      cy.get('.results:visible .result').first().click();
      cy.contains('button', 'Compare').click();
      cy.wait('@compareArticles');

      cy.get('input.search').eq(1).clear().type('Water');
      cy.contains('.results:visible .result', /^Water$/).click();

      cy.url().should('include', '/#/compare/Alien/Water');
      cy.wait('@compareAlienWater');
    });

    it('does not navigate to /null when project autocompletes resolve at different times', () => {
      cy.fixture('projects.json').then((projects) => {
        let count = 0;
        cy.intercept('v1/projects/', (req) => {
          count += 1;
          req.reply({
            delay: count === 2 ? 150 : 0,
            body: projects,
          });
        }).as('staggeredProjects');
      });

      cy.visit('/#/compare/Alien/Aesthetics');
      cy.wait(['@staggeredProjects', '@staggeredProjects']);
      cy.wait('@compareArticles');

      cy.url().should('not.include', '/null');
      cy.url().should('include', '/#/compare/Alien/Aesthetics');
      cy.get('input.search').eq(0).should('have.value', 'Alien');
      cy.get('input.search').eq(1).should('have.value', 'Aesthetics');
      cy.contains('Alien vs. Predator (film)');
    });

    it('resets page when changing a rating dropdown on page 2+ while preserving initial page=2 load', () => {
      cy.fixture('articles_alien_predator.json').then((articles) => {
        cy.intercept('v1/projects/Alien/articles?projectB=Aesthetics&page=2', {
          ...articles,
          articles: articles.articles.map((article) => [article, article]),
        }).as('comparePage2');
        cy.intercept(
          'v1/projects/Alien/articles?quality=FA-Class&projectB=Aesthetics',
          {
            ...articles,
            articles: articles.articles.map((article) => [article, article]),
          }
        ).as('compareFA');
      });

      cy.visit('/#/compare/Alien/Aesthetics?page=2');
      cy.wait('@comparePage2');
      cy.url().should('include', 'page=2');

      cy.get('select').eq(0).select('FA-Class');

      cy.wait('@compareFA');
      cy.url().should('include', 'quality=FA-Class');
      cy.url().should('not.include', 'page=2');
      cy.get('#page-input').should('have.value', '1');
    });

    it('resets page when changing the filter bar name pattern on page 2+', () => {
      cy.fixture('articles_alien_predator.json').then((articles) => {
        cy.intercept('v1/projects/Alien/articles?projectB=Aesthetics&page=2', {
          ...articles,
          articles: articles.articles.map((article) => [article, article]),
        }).as('comparePage2');
        cy.intercept(
          'v1/projects/Alien/articles?projectB=Aesthetics&articlePattern=Predator',
          {
            ...articles,
            articles: articles.articles.map((article) => [article, article]),
          }
        ).as('comparePredator');
      });

      cy.visit('/#/compare/Alien/Aesthetics?page=2');
      cy.wait('@comparePage2');

      cy.get('#updateName').type('Predator');
      cy.get('#updateRating').click();

      cy.wait('@comparePredator');
      cy.url().should('include', 'articlePattern=Predator');
      cy.url().should('not.include', 'page=2');
      cy.get('#page-input').should('have.value', '1');
    });

    it('resets unsupported filters to None Selected when switching Project A or Project B', () => {
      cy.fixture('category_links_sorted_alien.json').then((alienLinks) => {
        const customLinks = {
          quality: {
            'Book-Class': {
              href: 'https://en.wikipedia.org/wiki/Book',
              text: 'Book',
            },
            'FA-Class': alienLinks.quality['FA-Class'],
          },
          importance: {
            'Core biography articles': {
              href: 'https://en.wikipedia.org/wiki/Core',
              text: 'Core biography articles',
            },
            'Top-Class': alienLinks.importance['Top-Class'],
          },
        };
        cy.intercept('v1/projects/Alien/category_links/sorted', customLinks).as(
          'alienCustomLinks'
        );
        cy.intercept(
          'v1/projects/Aesthetics/category_links/sorted',
          customLinks
        ).as('aestheticsCustomLinks');

        cy.intercept('v1/projects/Water/category_links/sorted', {
          body: alienLinks,
        }).as('waterLinks');
      });

      cy.fixture('articles_alien_predator.json').then((articles) => {
        const paired = {
          ...articles,
          articles: articles.articles.map((article) => [article, article]),
        };
        cy.intercept(
          {
            pathname: '**/v1/projects/Alien/articles',
            query: {
              quality: 'FA-Class',
              importance: 'Core biography articles',
              qualityB: 'Book-Class',
              projectB: 'Aesthetics',
            },
          },
          paired
        ).as('initialCompare');
        cy.intercept(
          {
            pathname: '**/v1/projects/Water/articles',
            query: {
              quality: 'FA-Class',
              qualityB: 'Book-Class',
              projectB: 'Aesthetics',
            },
          },
          paired
        ).as('waterCompare');
        cy.intercept(
          {
            pathname: '**/v1/projects/Water/articles',
            query: {
              quality: 'FA-Class',
              projectB: 'Water',
            },
          },
          paired
        ).as('waterWaterCompare');
      });

      cy.visit(
        '/#/compare/Alien/Aesthetics?quality=FA-Class&importance=Core+biography+articles&qualityB=Book-Class'
      );
      cy.wait(['@alienCustomLinks', '@aestheticsCustomLinks']);
      cy.wait('@initialCompare');

      cy.get('input.search').eq(0).clear().type('Water');
      cy.contains('.results:visible .result', /^Water$/).click();
      cy.wait('@waterLinks');
      cy.wait('@waterCompare');

      cy.get('select').eq(0).should('have.value', 'FA-Class');
      cy.get('select').eq(1).should('have.value', '');
      cy.url().should('include', 'quality=FA-Class');
      cy.url().should('not.include', 'importance=Core');
      cy.url().should('not.include', 'importance=High-Class');

      cy.get('input.search').eq(1).clear().type('Water');
      cy.contains('.results:visible .result', /^Water$/).click();
      cy.wait('@waterWaterCompare');

      cy.get('select').eq(2).should('have.value', '');
      cy.url().should('not.include', 'qualityB=Book-Class');
      cy.url().should('not.include', 'qualityB=A-Class');
    });

    it('clears both unsupported ratings in the URL and article request on a project switch', () => {
      cy.intercept('v1/projects/Alien/category_links/sorted', {
        quality: { 'Book-Class': 'Book' },
        importance: { 'Core biography articles': 'Core biography articles' },
      });
      cy.fixture('articles_alien_predator.json').then((articles) => {
        cy.intercept('v1/projects/*/articles?*', (req) => {
          if (req.query.quality || req.query.importance) {
            req.reply({
              articles: [],
              pagination: { ...articles.pagination, total: 0, total_pages: 0 },
            });
            return;
          }
          req.alias = 'clearedRatings';
          req.reply({
            ...articles,
            articles: articles.articles.map((article) => [article, article]),
          });
        });
      });

      cy.visit(
        '/#/compare/Alien/Aesthetics?quality=Book-Class&importance=Core+biography+articles&qualityB=FA-Class'
      );
      cy.get('#project-a-quality').should('have.value', 'Book-Class');
      cy.get('#project-a-importance').should(
        'have.value',
        'Core biography articles'
      );
      cy.contains('No results to display');

      cy.get('input.search').first().clear().type('Water');
      cy.contains('.results:visible .result', /^Water$/).click();

      cy.get('#project-a-quality').should('have.value', '');
      cy.get('#project-a-importance').should('have.value', '');
      cy.location('hash').should(
        'eq',
        '#/compare/Water/Aesthetics?qualityB=FA-Class'
      );
      cy.wait('@clearedRatings').its('request.query').should('deep.equal', {
        projectB: 'Aesthetics',
        qualityB: 'FA-Class',
      });
      cy.contains('Alien vs. Predator (film)');
    });

    it('renders Project B rating classes that do not exist in Project A', () => {
      cy.fixture('category_links_alien.json').then((alienLinks) => {
        const projectALinks = { ...alienLinks };
        delete projectALinks['Category-Class'];
        cy.intercept('v1/projects/Alien/category_links', projectALinks).as(
          'alienCategoryLinks'
        );
        cy.intercept('v1/projects/Aesthetics/category_links', {
          ...alienLinks,
          'Core biography articles': {
            href: 'https://en.wikipedia.org/wiki/Core',
            text: 'Core biography articles',
          },
        }).as('aestheticsCategoryLinks');
      });

      cy.fixture('articles_alien_predator.json').then((articles) => {
        const paired = {
          ...articles,
          articles: [
            [
              articles.articles[0],
              {
                ...articles.articles[0],
                project: 'Aesthetics',
                importance: 'Core biography articles',
                quality: 'Category-Class',
              },
            ],
          ],
          pagination: {
            ...articles.pagination,
            display: { start: 1, end: 1, num_rows: 100 },
            total: 1,
            total_pages: 1,
          },
        };
        cy.intercept(
          'v1/projects/Alien/articles?projectB=Aesthetics*',
          paired
        ).as('compareCustom');
      });

      cy.visit('/#/compare/Alien/Aesthetics');
      cy.wait([
        '@compareCustom',
        '@alienCategoryLinks',
        '@aestheticsCategoryLinks',
      ]);

      cy.get('tbody tr').eq(0).find('td').as('cells');
      cy.get('@cells').eq(6).should('contain.text', 'Core biography articles');
      cy.get('@cells')
        .eq(7)
        .should('contain.text', 'Category')
        .and('have.class', 'Category');
    });
  });
});
