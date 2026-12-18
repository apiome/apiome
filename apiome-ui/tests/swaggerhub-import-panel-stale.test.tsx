/**
 * SwaggerHub import: an answer for inputs that have since changed is dropped (RCU-70, #7874).
 *
 * Before the fix, fetching API A, then editing the form to B while A was in flight, published A's
 * specification to the wizard under a form that showed B.
 */

import React from 'react';
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import '@testing-library/jest-dom';

const fetchFromSwaggerHub = jest.fn();

jest.mock('../src/app/utils/swaggerhub-import', () => ({
  fetchFromSwaggerHub: (options: unknown) => fetchFromSwaggerHub(options),
  validateSwaggerHubOptions: () => ({ valid: true }),
}));
jest.mock('../src/app/utils/openapi-analyzer', () => ({
  extractFileMetadata: () => null,
}));

import { SwaggerHubImportPanel } from '../src/app/components/ade/dashboard/SwaggerHubImportPanel';

/** A promise resolved from outside, to order two answers by hand. */
function deferred<T>() {
  let resolve: (value: T) => void = () => {};
  const promise = new Promise<T>((r) => { resolve = r; });
  return { promise, resolve };
}

const result = (api: string) => ({
  success: true,
  content: `{"info":{"title":"${api}"}}`,
  filename: `${api}.json`,
  version: '1.0.0',
});

const setApi = (value: string) =>
  fireEvent.change(screen.getByPlaceholderText('e.g., petstore'), { target: { value } });
const fetchButton = () => screen.getByRole('button', { name: /test & fetch/i });

beforeEach(() => {
  fetchFromSwaggerHub.mockReset();
});

describe('SwaggerHubImportPanel — overlapping requests', () => {
  it('drops an answer that arrives after the form was edited', async () => {
    const first = deferred<ReturnType<typeof result>>();
    fetchFromSwaggerHub.mockReturnValueOnce(first.promise);
    const onSpecificationFetched = jest.fn();
    render(<SwaggerHubImportPanel onSpecificationFetched={onSpecificationFetched} />);

    fireEvent.change(screen.getByPlaceholderText('e.g., myorg'), { target: { value: 'acme' } });
    setApi('api-a');
    fireEvent.click(fetchButton());
    await waitFor(() => expect(fetchFromSwaggerHub).toHaveBeenCalledTimes(1));

    // The form now shows B; A's answer arrives afterwards.
    setApi('api-b');
    await act(async () => {
      first.resolve(result('api-a'));
      await first.promise;
    });

    expect(onSpecificationFetched).not.toHaveBeenCalled();
    expect(screen.queryByText(/Successfully fetched specification/)).not.toBeInTheDocument();
    // The button is released, so B can be fetched.
    expect(fetchButton()).toBeEnabled();
  });

  it('publishes only the newest of two fetches', async () => {
    const first = deferred<ReturnType<typeof result>>();
    const second = deferred<ReturnType<typeof result>>();
    fetchFromSwaggerHub.mockReturnValueOnce(first.promise).mockReturnValueOnce(second.promise);
    const onSpecificationFetched = jest.fn();
    render(<SwaggerHubImportPanel onSpecificationFetched={onSpecificationFetched} />);

    fireEvent.change(screen.getByPlaceholderText('e.g., myorg'), { target: { value: 'acme' } });
    setApi('api-a');
    fireEvent.click(fetchButton());
    setApi('api-b');
    fireEvent.click(fetchButton());
    await waitFor(() => expect(fetchFromSwaggerHub).toHaveBeenCalledTimes(2));

    // B answers first, then A answers late.
    await act(async () => {
      second.resolve(result('api-b'));
      await second.promise;
    });
    await act(async () => {
      first.resolve(result('api-a'));
      await first.promise;
    });

    expect(onSpecificationFetched).toHaveBeenCalledTimes(1);
    expect(onSpecificationFetched.mock.calls[0][1]).toBe('api-b.json');
    expect(screen.getByText(/Fetched api-b\.json/)).toBeInTheDocument();
  });

  it('still publishes an answer for the inputs on screen', async () => {
    fetchFromSwaggerHub.mockResolvedValue(result('api-a'));
    const onSpecificationFetched = jest.fn();
    render(<SwaggerHubImportPanel onSpecificationFetched={onSpecificationFetched} />);

    fireEvent.change(screen.getByPlaceholderText('e.g., myorg'), { target: { value: 'acme' } });
    setApi('api-a');
    fireEvent.click(fetchButton());

    await waitFor(() => expect(onSpecificationFetched).toHaveBeenCalledTimes(1));
    expect(onSpecificationFetched.mock.calls[0][1]).toBe('api-a.json');
  });
});
