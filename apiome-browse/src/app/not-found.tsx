import Link from 'next/link';

/**
 * The page for an address that does not exist, or that names something not public (RCB-30, #7609).
 * It never says which: a private API and a missing one look the same.
 */
export default function NotFound() {
  return (
    <div className="portal-page" data-testid="not-found">
      <div className="portal-card">
        <p className="portal-eyebrow">404</p>
        <h1 className="portal-title">There is nothing public at this address.</h1>
        <p className="portal-body">
          The link may be mistyped, or what it named was moved, unpublished or never public. Something published a
          moment ago can take a few minutes to appear.
        </p>
        <div className="portal-form">
          <Link className="portal-button" href="/">
            Browse the API Library
          </Link>
          <Link className="portal-link" href="/search">
            Search for it
          </Link>
        </div>
      </div>
    </div>
  );
}
