import StatusDot from '../../src/components/selections/StatusDot.vue';
import { SELECTION_STATUSES, STATUSES } from '../../src/lib/selections.js';

describe('<StatusDot />', () => {
  const allStatuses = [
    ...Object.values(STATUSES),
    ...Object.values(SELECTION_STATUSES),
  ];

  allStatuses.forEach((status) => {
    it(`renders the ${status.key} label and dot color`, () => {
      cy.mount(StatusDot, { props: { status } });

      cy.contains(status.label).should('be.visible');
      cy.get('[aria-hidden="true"]').should('have.class', status.dot);
    });
  });

  it('hides the dot from screen readers', () => {
    cy.mount(StatusDot, { props: { status: STATUSES.expired } });

    cy.get('[aria-hidden="true"]').should('have.text', '');
    cy.get('[aria-hidden="true"]')
      .parent()
      .invoke('text')
      .invoke('trim')
      .should('eq', 'Expired');
  });

  it('updates when the status prop changes', () => {
    cy.mount(StatusDot, { props: { status: STATUSES.building } }).then(
      ({ wrapper }) => wrapper.setProps({ status: STATUSES.ready })
    );

    cy.contains('Up to date').should('be.visible');
    cy.contains('Building…').should('not.exist');
    cy.get('[aria-hidden="true"]').should('have.class', 'bg-ok');
  });
});
