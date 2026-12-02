# Enable photo mode

Photo mode keeps the standard test pattern and fills the empty lower half of the page with a colorful photo from Unsplash: the photo on the left, its title, photographer, location, camera settings and color palette on the right.

![Photo page sample](../images/sample-photo.jpg)

## 1. Get an Unsplash access key

1. Sign in at [unsplash.com/developers](https://unsplash.com/developers) and choose **New Application**.
2. Accept the API guidelines and give the app a name, for example "Nozzler".
3. On the app's page, copy the **Access Key**. You do not need the Secret Key.

A new app starts in demo mode, which allows 50 API requests per hour. Nozzler uses one request per print, so demo mode is plenty.

## 2. Turn it on

Add these to `.env`:

```
PATTERN=photo
UNSPLASH_ACCESS_KEY=your-access-key
```

Apply the change:

```bash
docker compose up -d
```

## 3. Try it

Preview without printing:

```bash
docker compose exec nozzler python /app/nozzler.py --dry-run --save-pattern /tmp/preview.jpg
docker compose cp nozzler:/tmp/preview.jpg .
```

Or print one now:

```bash
docker compose exec nozzler python /app/nozzler.py
```

The log names the photo it picked:

```
INFO    Picked Unsplash photo AbC123xyz (colorfulness 96, best of 10)
```

## Optional: change what kind of photos you get

| Setting | Default | Effect |
|---|---|---|
| `UNSPLASH_QUERY` | `colorful` | Search term, e.g. `flowers`, `neon`, `coral reef`. Empty means any photo |
| `UNSPLASH_CANDIDATES` | `10` | How many random photos to score (1 to 30). More candidates means a more colorful winner on average, at no extra API cost |

## If something goes wrong

If the key is wrong, the hourly limit is reached, or Unsplash is down, Nozzler logs a warning and prints the plain test pattern instead:

```
WARNING No photo (Unsplash API HTTP 401 (check UNSPLASH_ACCESS_KEY)); printing the test pattern alone.
```

The maintenance print still happens. Check `docker compose logs nozzler` after the first scheduled run to confirm photos are coming through.

If `PATTERN=photo` is set with no key at all, Nozzler refuses to start the run and says so. That's deliberate: it treats the missing key as a configuration mistake.

To learn how the photo is chosen and placed, see [Test page design](../explanation/test-page.md#photo-mode).
