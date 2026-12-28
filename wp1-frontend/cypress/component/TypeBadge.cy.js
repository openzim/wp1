import TypeBadge from '../../src/components/selections/TypeBadge.vue';
import { MODEL_LABELS } from '../../src/lib/selections.js';

describe('<TypeBadge />', () => {
  Object.entries(MODEL_LABELS).forEach(([fragment, label]) => {
    it(`labels wp1.selection.models.${fragment} as ${label}`, () => {
      cy.mount(TypeBadge, {
        props: { model: `wp1.selection.models.${fragment}` },
      });

      cy.get('.wp1r-badge').should('have.text', label);
    });
  });

  it('accepts a bare model fragment', () => {
    cy.mount(TypeBadge, { props: { model: 'sparql' } });

    cy.get('.wp1r-badge').should('have.text', 'SPARQL');
  });

  it('falls back to the raw fragment for an unknown model', () => {
    cy.mount(TypeBadge, {
      props: { model: 'wp1.selection.models.brand_new' },
    });

    cy.get('.wp1r-badge').should('have.text', 'brand_new');
  });
});
