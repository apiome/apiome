/**
 * `/robots.txt` of the application (#8244).
 *
 * @jest-environment node
 */
import robots from '../src/app/robots';

describe('robots.txt', () => {
  it('asks every crawler to stay out of every path', () => {
    expect(robots()).toEqual({ rules: { userAgent: '*', disallow: '/' } });
  });
});
