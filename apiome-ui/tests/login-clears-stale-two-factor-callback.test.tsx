/**
 * RCU-20 (#7824): the login page drops a post-2FA callback that an earlier, abandoned password
 * sign-in left in `sessionStorage`, so it can never override the destination of a later challenge.
 */
import React from 'react';
import { render } from '@testing-library/react';
import '@testing-library/jest-dom';
import { TWO_FACTOR_CALLBACK_STORAGE_KEY } from '@lib/auth/two-factor-callback';

jest.mock('@lib/auth/session-client', () => ({
  signIn: jest.fn(),
}));

jest.mock('../lib/db/helper', () => ({}));

jest.mock('@/app/hooks/useDarkMode', () => ({
  useDarkMode: () => false,
}));

import LoginClient from '../src/app/login/LoginClient';

describe('LoginClient stale 2FA callback', () => {
  beforeEach(() => {
    window.sessionStorage.clear();
  });

  it('clears the stored 2FA callback when the login page mounts', () => {
    window.sessionStorage.setItem(TWO_FACTOR_CALLBACK_STORAGE_KEY, '/\t/evil.example');

    render(<LoginClient ssoProviders={[]} callbackUrl="/ade" />);

    expect(window.sessionStorage.getItem(TWO_FACTOR_CALLBACK_STORAGE_KEY)).toBeNull();
  });

  it('leaves unrelated session storage alone', () => {
    window.sessionStorage.setItem('apiome:other', 'keep');

    render(<LoginClient ssoProviders={[]} callbackUrl="/ade" />);

    expect(window.sessionStorage.getItem('apiome:other')).toBe('keep');
  });
});
