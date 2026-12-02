# Ironstride programs

Lifting programs and running plans that Ironstride lists under **More programs**. Each one is a file made in
Ironstride's own program editor. When a change reaches `main`, a check reads every file and the site is
published at `https://programs.dannydominguez.dev/`. Phones pick it up the next time someone opens More programs.

## Add a program

1. In Ironstride, build or edit the program, then tap **Share** at the top of the editor and save the file
   (Save to Files, AirDrop, Mail and so on).
2. Upload it on GitHub (**Add file › Upload files**), in the right folder:
   - lifting programs: `programs/`
   - running plans: `running-plans/`
3. Commit to `main`. The check runs, and a few minutes later the program is in the app.

The file name is the program's identity: `programs/strength-for-runners.json` is the program
`strength-for-runners`. Use lowercase words joined by hyphens (Share already names the file that way). The
`id` inside the file does not matter; Ironstride replaces it.

## Change a program

Upload the new file under the **same file name** in the same folder, replacing the old one. That is an update:

- People who downloaded it but have not started it get the new version without being asked.
- People partway through are asked ("Updated program. Use it?"). A yes changes only the days they have not
  done; their history stays.

If you renamed the program in the app, Share names the file after the new name. Rename the file back to the old
name before uploading, or it is a new program beside the old one.

## Remove a program

Delete its file. It leaves the list; people who downloaded it keep it.

## Try one out first

Put the file under `testing/programs/` or `testing/running-plans/`. Only TestFlight builds see those. A file there
with the same name as a live one is the try-out of that program's next version. Move it to the live folder when
it is right.

## When the check fails

Nothing is published, the last good site stays live, and GitHub emails you. The **Actions** tab names each file
and what is wrong with it. Fix it and commit again.

The check reads a file the way Ironstride does: every field it needs, nothing it does not know, the right
number of days or runs a week, and only exercises listed in `known-exercises.txt`. Update that list only once an
Ironstride that has the new exercises is live on the App Store, or older phones cannot use the program.

Only `.json` files, `.gitkeep` and `README.md` may sit in the program folders. The check does not look at
ranges (sets, rest, distances): Ironstride checks those when it downloads a file, and its editor never saves a
program outside them, so upload files made by Share rather than written by hand.

## Run the check yourself

```
python3 -m unittest discover -s tests -v
rm -rf _site && python3 scripts/build_catalog.py . _site
```

## Where it is published

GitHub Pages (Settings › Pages › Source: GitHub Actions), from the **Check and publish** workflow on `main`
only. The address
`programs.dannydominguez.dev` is set in the repo's **Settings › Pages** (custom domain), with a DNS record
`programs CNAME danieldominguez8.github.io` at the domain's DNS host. Paths in both catalogs are from the
site's root (`testing/catalog.json` lists `testing/programs/…`).
