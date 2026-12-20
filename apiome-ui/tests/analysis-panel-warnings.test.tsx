/**
 * The Import wizard's analysis panel shows every warning (#7873, RCU-69): the list opens with the
 * first five, and a toggle opens the rest — what a converter dropped is among them.
 */

import React from 'react';
import { fireEvent, render, screen } from '@testing-library/react';
import '@testing-library/jest-dom';
import { describe, expect, test } from '@jest/globals';

import { AnalysisPanel } from '@/app/components/ade/dashboard/AnalysisPanel';
import { analyzeSpecification } from '@/app/utils/openapi-analyzer';

/** A GraphQL schema whose import leaves several notes: custom scalars, directives, the roots. */
const SDL = `
  directive @auth on OBJECT
  scalar Money
  scalar Sku
  scalar Barcode
  scalar Weight
  scalar Colour
  scalar Size
  type Query { product: Product }
  type Mutation { rename(name: String!): Product }
  type Product { sku: Sku price: Money barcode: Barcode weight: Weight colour: Colour size: Size }
`;

describe('AnalysisPanel warnings', () => {
  test('opens with five warnings and a toggle that shows all of them', async () => {
    const analysis = await analyzeSpecification(SDL, 'shop.graphql');
    const messages = analysis.warnings.map((warning) => warning.message);
    expect(messages.length).toBeGreaterThan(5);
    const dropped = messages.find((message) => message.includes('Dropped 2 root operation type(s)'));
    expect(dropped).toBeDefined();

    render(<AnalysisPanel fileName="shop.graphql" analysis={analysis} />);

    const toggle = screen.getByTestId('analysis-warnings-toggle');
    expect(toggle).toHaveTextContent(`Show all ${messages.length} warnings`);
    expect(toggle).toHaveAttribute('aria-expanded', 'false');
    expect(screen.getByText(messages[0])).toBeInTheDocument();
    expect(screen.queryByText(messages[messages.length - 1])).not.toBeInTheDocument();

    fireEvent.click(toggle);

    for (const message of new Set(messages)) {
      expect(screen.getAllByText(message).length).toBeGreaterThan(0);
    }
    expect(toggle).toHaveTextContent('Show fewer warnings');
    expect(toggle).toHaveAttribute('aria-expanded', 'true');

    fireEvent.click(toggle);
    expect(screen.queryByText(messages[messages.length - 1])).not.toBeInTheDocument();
  });

  test('shows no toggle for five warnings or fewer', async () => {
    const analysis = await analyzeSpecification('type Product { sku: ID }', 'shop.graphql');
    expect(analysis.warnings.length).toBeLessThanOrEqual(5);
    render(<AnalysisPanel fileName="shop.graphql" analysis={analysis} />);
    expect(screen.queryByTestId('analysis-warnings-toggle')).not.toBeInTheDocument();
  });
});
