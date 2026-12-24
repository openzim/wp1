import RatingSelect from '../../src/components/RatingSelect.vue';

const qualitySelect = () => cy.get('select').eq(0);
const importanceSelect = () => cy.get('select').eq(1);

const mountRatingSelect = (props = {}) => {
  const onRatingSelect = cy.spy().as('ratingSelect');
  return cy.mount(RatingSelect, { props: { ...props, onRatingSelect } });
};

describe('<RatingSelect />', () => {
  beforeEach(() => {
    cy.intercept('GET', '**/v1/projects/Alien/category_links/sorted', {
      fixture: 'category_links_sorted_alien.json',
    }).as('alienLinks');
  });

  describe('without a project', () => {
    it('disables both selects and fetches nothing', () => {
      cy.intercept('GET', '**/category_links/sorted', cy.spy().as('anyLinks'));
      mountRatingSelect();

      qualitySelect().should('be.disabled');
      importanceSelect().should('be.disabled');
      qualitySelect().find('option').should('have.length', 0);
      cy.get('@anyLinks').should('not.have.been.called');
    });
  });

  describe('with a project', () => {
    it("loads the project's classes into both selects", () => {
      mountRatingSelect({ projectId: 'Alien' });
      cy.wait('@alienLinks');

      qualitySelect().should('not.be.disabled');
      importanceSelect().should('not.be.disabled');
      qualitySelect().find('option').should('contain', 'FA');
      importanceSelect().find('option').should('contain', 'Top');
      // Plain-string entries render as-is.
      importanceSelect().find('option').should('contain', '---');
    });

    it('adds a None Selected option that is selected by default', () => {
      mountRatingSelect({ projectId: 'Alien' });
      cy.wait('@alienLinks');

      qualitySelect()
        .find('option[value=""]')
        .invoke('text')
        .invoke('trim')
        .should('eq', 'None Selected');
      qualitySelect().should('have.value', '');
      importanceSelect().should('have.value', '');
    });

    it('preselects the initial quality and importance', () => {
      mountRatingSelect({
        projectId: 'Alien',
        initialQuality: 'FA-Class',
        initialImportance: 'Top-Class',
      });
      cy.wait('@alienLinks');

      qualitySelect().should('have.value', 'FA-Class');
      importanceSelect().should('have.value', 'Top-Class');
    });

    it('does not emit on the first load', () => {
      mountRatingSelect({ projectId: 'Alien' });
      cy.wait('@alienLinks');

      qualitySelect().should('not.be.disabled');
      cy.get('@ratingSelect').should('not.have.been.called');
    });

    it('emits both values when either select changes', () => {
      mountRatingSelect({ projectId: 'Alien' });
      cy.wait('@alienLinks');

      qualitySelect().select('FA-Class');
      cy.get('@ratingSelect').should('have.been.calledWith', {
        quality: 'FA-Class',
        importance: '',
      });

      importanceSelect().select('High-Class');
      cy.get('@ratingSelect').should('have.been.calledWith', {
        quality: 'FA-Class',
        importance: 'High-Class',
      });
    });
  });

  it('loads classes and emits when a project is chosen later', () => {
    mountRatingSelect().then(({ wrapper }) =>
      wrapper.setProps({ projectId: 'Alien' })
    );
    cy.wait('@alienLinks');

    qualitySelect().should('not.be.disabled');
    cy.get('@ratingSelect').should('have.been.calledOnceWith', {
      quality: '',
      importance: '',
    });
  });
});
