# Test page design

This page explains what the printed page is doing for your printer, and how photo mode chooses and lays out its photo.

## What keeps nozzles healthy

An inkjet print head has a row of tiny nozzles for each ink color. Ink sitting in a nozzle slowly dries and thickens at the opening. A nozzle that fires regularly clears itself; one that sits unused for weeks can clog. The printer's own head cleaning forces ink through every nozzle at once, which works but uses a lot of ink.

So the goal of a maintenance page is simple: **make every nozzle of every color fire, regularly, using as little ink as that takes.**

## The solid bars do the work

![Compact test page](../images/sample-compact.jpg)

The head prints in horizontal passes. Within one pass, each color's nozzles sit in a vertical column, each one responsible for one horizontal strip of the page. A solid bar of a color that is **taller than one pass** covers every strip, so every nozzle of that color fires, many times over across the width of the bar.

That is why the page has one solid bar each of cyan, magenta, yellow and black, and why bar height (`BAR_HEIGHT`) matters more than width. The colors are pure sRGB primaries (for example `#00FFFF` for cyan), which a printer renders almost entirely with the matching ink.

## The grid is for you

Below the bars is a grid of short staggered lines in each color, modeled on the printer's own nozzle check. It doesn't do much maintenance, but it shows how the head is doing. When nozzles clog, the lines they print go missing, and the gaps are easy to see. Check the grid now and then: clean grids mean you can print less often, gaps mean more often. See [Tune the schedule and ink use](../how-to/tune-maintenance.md).

## The full pattern

`PATTERN=full` adds red, green and blue bars and a gray ramp. The extra bars fire two inks at once in different proportions, and the ramp exercises light and dark densities, which also shows color balance and banding. It's a heavier workout for when a printer has gone a while without use.

## Photo mode

The compact pattern only fills the top half of the page. Photo mode keeps that pattern exactly as is and fills the rest with a photo and its details.

![Photo page](../images/sample-photo.jpg)

### Why a photo

A photo puts down far more ink than the bars, across every channel and at many densities. Some regions use one ink heavily, others mix all four lightly. It's a denser workout and a more interesting page. The pattern stays above it because the photo can't promise to fire every nozzle (a photo with no yellow in it won't exercise the yellow nozzles), and because the nozzle grid is still the way to spot clogs.

### Choosing a colorful photo

Searching Unsplash for "colorful" doesn't guarantee a colorful picture; plenty of muted photos are tagged that way. So Nozzler asks for several random candidates at once (`UNSPLASH_CANDIDATES`, default 10) and measures each one.

The measure is the Hasler and Suesstrunk colorfulness metric (2003). It compares the red-green and yellow-blue differences across the image's pixels: how far colors stray from gray, and how much they vary. A gray image scores near 0; vivid images score above 80 or so. Nozzler scores each candidate's small thumbnail and prints the highest scorer.

This costs nothing extra. All candidates come from a single API request, and thumbnails are served by Unsplash's image servers, which don't count against the API's hourly limit. Each print uses one API request, whatever the candidate count.

### Fitting the photo to the page

The space for the photo is a fixed box: the left 58% of the printable width, from below the pattern to the bottom margin. Rather than shrink the photo to fit (leaving blank bands, so less ink), Nozzler asks Unsplash's image service to crop it to exactly that box. The service's `crop=entropy` mode keeps the busiest, most detailed region of the photo, which tends to be the most colorful part too.

### The details column

The right side lists the photo's title, the photographer, location, camera settings, publish date, likes, its colorfulness score and its Unsplash link, followed by color swatches taken from the photo itself. The swatches come from reducing the photo to its main colors, so they show what the page is actually printing, plus Unsplash's own dominant color first. They fill whatever space the text leaves.

### Following Unsplash's rules

Unsplash's API guidelines ask apps to credit the photographer and Unsplash, and to report each download to a tracking endpoint. The page prints "Photo by ... on Unsplash", and Nozzler calls the tracking endpoint once per print.

### When there is no photo

Photo mode depends on an outside service, and the maintenance print matters more than the picture. If the key is rejected, the hourly limit is reached, or Unsplash is unreachable, Nozzler logs a warning and prints the plain pattern. A missing key is handled differently: that's a setup mistake, not bad luck, so the run stops with a configuration error and you find out the first time it runs.
