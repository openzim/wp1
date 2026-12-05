import ClassIcon from '../../src/components/ClassIcon.vue';

describe('<ClassIcon />', () => {
  beforeEach(() => {
    // The icons are hotlinked from Wikimedia Commons; keep the tests offline.
    cy.intercept({ hostname: 'upload.wikimedia.org' }, { statusCode: 204 });
  });

  const icons = [
    { label: 'FA', title: 'Featured article', file: 'Featured_article_star' },
    { label: 'FL', title: 'Featured list', file: 'Featured_article_star' },
    { label: 'FM', title: 'Featured media', file: 'Featured_article_star' },
    { label: 'GA', title: 'Good article', file: 'Symbol_support_vote' },
    { label: 'A', title: 'A-Class', file: 'Symbol_a_class' },
  ];

  icons.forEach(({ label, title, file }) => {
    it(`renders the ${title} icon for ${label}`, () => {
      cy.mount(ClassIcon, { props: { label } });

      cy.get('img').should('have.attr', 'title', title);
      cy.get('img').should('have.attr', 'alt').and('not.be.empty');
      cy.get('img').should('have.attr', 'src').and('include', file);
      cy.get('img').should('have.attr', 'srcset').and('include', file);
    });
  });

  it('defaults to a 14px icon', () => {
    cy.mount(ClassIcon, { props: { label: 'FA' } });

    cy.get('img')
      .should('have.attr', 'width', '14')
      .and('have.attr', 'height', '14');
  });

  it('uses the size prop', () => {
    cy.mount(ClassIcon, { props: { label: 'GA', size: 20 } });

    cy.get('img')
      .should('have.attr', 'width', '20')
      .and('have.attr', 'height', '20');
  });

  ['B', 'Start', 'Stub', 'fa', ''].forEach((label) => {
    it(`renders nothing for ${JSON.stringify(label)}`, () => {
      cy.mount(ClassIcon, { props: { label } });

      cy.get('[data-cy-root]').find('img').should('not.exist');
    });
  });

  it('renders nothing without a label', () => {
    cy.mount(ClassIcon);

    cy.get('[data-cy-root]').find('img').should('not.exist');
  });
});
