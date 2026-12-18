import ArticleTablePagination from '../../src/components/ArticleTablePagination.vue';

// The numbered page buttons, excluding Prev/Next.
const pageButtons = () =>
  cy.get('button').filter((_, el) => /^\d+$/.test(el.textContent.trim()));

const pageLabels = () =>
  pageButtons().then(($buttons) =>
    [...$buttons].map((button) => button.textContent.trim())
  );

const pageButton = (n) => cy.contains('button', new RegExp(`^\\s*${n}\\s*$`));

const mountPagination = (props) => {
  const onUpdatePage = cy.spy().as('updatePage');
  return cy.mount(ArticleTablePagination, {
    props: { ...props, onUpdatePage },
  });
};

describe('<ArticleTablePagination />', () => {
  beforeEach(() => {
    // Wide enough for the md: layout with numbered page buttons.
    cy.viewport(1000, 600);
  });

  it('defaults to the first page when no page is given', () => {
    mountPagination({ totalPages: 3 });

    cy.contains('button', '← Prev').should('be.disabled');
    cy.contains('button', 'Next →').should('not.be.disabled');
    pageButton(1).should('have.class', 'bg-ink');
  });

  it('shows a button for every page when there are few pages', () => {
    mountPagination({ page: '2', totalPages: 4 });

    pageLabels().should('deep.equal', ['1', '2', '3', '4']);
  });

  it('shows at most five pages either side of the current page', () => {
    mountPagination({ page: '10', totalPages: 20 });

    pageLabels().should('deep.equal', [
      '5',
      '6',
      '7',
      '8',
      '9',
      '10',
      '11',
      '12',
      '13',
      '14',
      '15',
    ]);
  });

  it('highlights only the current page', () => {
    mountPagination({ page: '3', totalPages: 5 });

    cy.get('button.bg-ink').should('have.length', 1).and('contain', '3');
  });

  it('emits the clicked page number', () => {
    mountPagination({ page: '2', totalPages: 5 });

    pageButton(4).click();
    cy.get('@updatePage').should('have.been.calledOnceWith', 4);
  });

  it('does not emit when the current page is clicked', () => {
    mountPagination({ page: '2', totalPages: 5 });

    pageButton(2).click();
    cy.get('@updatePage').should('not.have.been.called');
  });

  it('emits the next and previous pages', () => {
    mountPagination({ page: '3', totalPages: 5 });

    cy.contains('button', 'Next →').click();
    cy.get('@updatePage').should('have.been.calledWith', 4);
    cy.contains('button', '← Prev').click();
    cy.get('@updatePage').should('have.been.calledWith', 2);
  });

  it('disables Next on the last page', () => {
    mountPagination({ page: '5', totalPages: 5 });

    cy.contains('button', 'Next →').should('be.disabled');
    cy.contains('button', '← Prev').should('not.be.disabled');
  });

  it('disables both buttons when there is a single page', () => {
    mountPagination({ page: '1', totalPages: 1 });

    cy.contains('button', '← Prev').should('be.disabled');
    cy.contains('button', 'Next →').should('be.disabled');
    pageLabels().should('deep.equal', ['1']);
  });

  it('follows the page prop', () => {
    mountPagination({ page: '1', totalPages: 5 }).then(({ wrapper }) =>
      wrapper.setProps({ page: '5' })
    );

    cy.get('button.bg-ink').should('contain', '5');
    cy.contains('button', 'Next →').should('be.disabled');
  });

  describe('on a narrow screen', () => {
    beforeEach(() => {
      cy.viewport(375, 667);
    });

    it('shows a page counter instead of numbered buttons', () => {
      mountPagination({ page: '2', totalPages: 7 });

      cy.contains('2 / 7').should('be.visible');
      pageButtons().should('not.be.visible');
      cy.contains('button', 'Next →').should('be.visible').click();
      cy.get('@updatePage').should('have.been.calledOnceWith', 3);
    });
  });
});
