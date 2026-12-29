# Learning note 1c: web interface and automatic checks

## What they do

The React page is built inside Docker and served by the API from the same address. GitHub Actions runs every check on each push without any secret.

**Why serve the page from the API?** One origin means no cross-origin rules to configure, and the session cookie can be `SameSite=Strict`.

## Walkthrough

1. A browser opens `/status`. FastAPI returns `index.html`, because the route exists only in the browser.
2. The page asks `/api/v1/health/ready` every 5 seconds.
3. A 503 is treated as an answer ("the database is down"), not as "the API is down".

## Internals that matter

- Unknown `/api/...` paths return 404, never the page. Otherwise a typing mistake would look like success.
- The content security policy allows only our own scripts.
- Node.js is needed only inside the build image, so it is not installed on Windows.

## Limits

- The workflow has been checked by running the same commands locally. It has not run on GitHub yet.
- `/docs` loads its scripts from a public CDN, so it needs internet access.

## Interview questions

**Why pin GitHub Actions to a commit?**
A tag can be moved to different code. A commit hash cannot.

**Why test inside the image that ships?**
It finds missing files and operating system differences that a test on the developer's machine would hide.
