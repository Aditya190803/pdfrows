# Security

## What pdfrows does with your files

- Extraction runs locally. pdfrows makes no network requests and uses no AI service.
- The web app reads uploads in memory and never writes PDFs to disk. Passwords given for encrypted
  PDFs are used for that one request and not stored.
- OCR runs the local `tesseract` program on a rendered image of the page, passed over a pipe.

## Web app protections

- Passwords are hashed with Werkzeug's salted hash (scrypt or PBKDF2, depending on the version).
- Sign-in cookies are signed, `HttpOnly` and `SameSite=Lax`; set `PDFROWS_SECURE_COOKIES=1` behind
  HTTPS to make them `Secure` and send HSTS.
- Every API call that changes something requires an `X-Requested-With` header, which a cross-site
  form cannot send (CSRF protection), plus a same-site cookie.
- Sign-in attempts are limited (5 failures per username and 20 per address in 15 minutes), as are
  sign-ups (10 per address per hour). Unknown usernames take as long to check as known ones.
- Changing a password, rejecting a user or "sign out everywhere" ends that user's other sessions.
- A strict Content-Security-Policy (no inline scripts or styles), `X-Frame-Options: DENY`,
  `nosniff`, `Referrer-Policy: no-referrer`, and `Cache-Control: no-store` on the API.
- The page inserts all PDF and user text with `textContent`, never as HTML.
- CSV output neutralises cells starting with `=`, `@`, `+` or `-` (unless the cell is a number), tab, CR and `|`,
  so a downloaded file cannot run spreadsheet formulas.
- Limits on upload size, pages, columns, rows, cell size, fields and templates per user.
- The data folder and the stored cookie key are readable only by the account running the app.

## Running it safely

- Put it behind HTTPS. Do not expose the plain HTTP port to the internet.
- If you use a reverse proxy, set `PDFROWS_TRUST_PROXY` to the number of proxies, so sign-in limits
  see real client addresses. Do not set it without a proxy, or clients can fake their address.
- Use `PDFROWS_REGISTRATION=closed` once your team has accounts, if strangers can reach the site.
- Keep `PDFROWS_SECRET_KEY` (or the generated key file) private. Changing it signs everyone out.
- PDF parsing uses pdfplumber and pdfminer.six; OCR uses pypdfium2 and Tesseract. Keep them updated.
  A malicious PDF can still make parsing slow, so keep the upload and page limits, and run the
  service under a process supervisor with a request timeout.

## Reporting a problem

Please report security issues privately to the maintainers rather than in a public issue.
