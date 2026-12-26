# Running the daily build online

Prepared 26 December 2026. Nothing is switched on, and nothing here has run on GitHub yet.

## The short plan

GitHub starts a computer for a few minutes each morning. It builds the edition, makes the audio, uploads it to
Firebase Hosting and sends the alert. Then the computer is erased. The laptop can stay off.

The code goes in a **private** GitHub repository. The steps are in `.github/workflows/daily.yml`.

| India time | What happens |
|---|---|
| 5:23 AM | Build, audio, upload |
| 6:53 AM | Second chance. Does nothing if the first one worked |
| 8:07 AM | Alert, if a story is big enough |
| 9:37 AM | Second chance for the alert |

GitHub can start a run late, or skip one when it is busy ([source][events]). So the alert may come some minutes after
8:07, or later on a bad day. It never comes before 8:05 AM or after 10 PM.

## What it costs

Nothing, as long as no card is added to the GitHub account. Without a card, GitHub stops the runs when the free part
is used up, instead of charging ([source][billing]).

**GitHub's free part for private repositories**

- **Time:** "$12 USD" of computer time a month ([source][billing]). A normal Linux computer costs "$0.006" a minute, so
  that is 2,000 minutes a month, or about 64 a day. Each job is rounded up to a whole minute ([source][price]).
- **Computer:** 2 processors, 8 GB of memory ([source][runners]).
- **Saved files (artifacts):** 500 MB ([source][billing]).
- **Cache:** 10 GB. Anything not used for 7 days is deleted ([source][cache]).

**What Almanac needs.** This is an estimate. How fast GitHub's computer makes audio is not known yet, so the
range runs from the laptop's speed (45 seconds for a minute of audio) to nearly 3 times slower.

| Edition | Audio in total | Minutes a day | Minutes a month | Fits in 2,000? |
|---|---|---|---|---|
| 3 stories, about 1 minute each (now) | 3.5 min | 16 to 20 | 480 to 620 | Yes |
| 3 stories, 3 minutes each | 9 min | 20 to 31 | 620 to 960 | Yes |
| 10 stories, about 1 minute each | 12 min | 22 to 37 | 680 to 1,150 | Yes |
| 10 stories, 3 minutes each | 30 min | 35 to 73 | 1,090 to 2,260 | Only if a minute of audio takes less than about 1.7 minutes |

The build job stops itself after 58 minutes, which keeps even the worst month at about the free limit. For 10 long stories the
audio step's own limit of 30 minutes must go up, so look at the real times first.

If it doesn't fit, use GitHub's ARM computer: it costs "$0.005" a minute, so 2,400 minutes. Or make the stories shorter. A public
repository has free minutes without a limit, but then everybody can see the code and download the saved database.

**Firebase, free plan.** 10 GB of storage and 10 GB of downloads a month ([source][hosting]).

- Old uploads count towards the storage. When it is full, no new edition can be uploaded. With 10 long stories one upload
  holds up to 100 MB, so about 100 days would fill it. Step 4 below prevents this.
- Over the download limit, the site stops until the next month. Ten 3-minute stories are about 14 MB, so that is about
  700 complete listens a month. With today's 1-minute stories it is about 1,900.

**Gemini, free plan.** 20 requests a day for this model, as Google's error message says. The day starts at midnight in
California ([source][gemini]): 1:30 PM in India, and 12:30 PM in the American summer.

- 3 stories need about 6 to 10 requests, 10 stories about 14 to 18, without any story being rewritten. With 10 stories, a few
  rewrites can reach the limit. The build then stops asking, and the edition is shorter.
- **A build on the laptop after 1:30 PM uses the requests of the next morning.**

## How it works

**The database.** After each run the database is saved in the private repository as an "artifact", a file beside the code and not
in its history. The next run takes the newest one and checks it. Copies are kept for 30 days.

- If no copy is found, the run stops with an error. It never starts again from nothing on its own.
- If the newest copy is damaged, the run stops. Open the run that saved it, delete that artifact, and the next run uses the one before.
- If all copies are lost, `start_fresh` begins with an empty database. Then no alert goes out for 4 days, so none can come twice.
  Stories still in the news may be written again. New stories get new numbers, so an old link never opens another story.

**The alert is never sent twice.** Before sending, the run saves a small note with the date. If it dies halfway, later runs see the
note and stay silent. If the database wasn't saved after that, alerts pause for 4 days.

**Audio.** The MP3s and the voice's files (350 MB) are in GitHub's cache. The voice's files are checked against the checksums in
`almanac/voice.py` on every run, and downloaded again if they are missing or wrong. If the MP3s are lost, only the older
stories lose their audio.

**One at a time.** A second run waits until the first one is finished.

**When something goes wrong**

- Gemini fails: the edition needs at least 1 written story from Almanac (`MIN_STORIES`), or nothing is uploaded and readers keep the last
  edition. Sample text is never uploaded.
- The audio fails: the stories go online without it, and the run is marked as failed.
- GitHub sends an email about a failed run. It goes to the person who last changed the timer lines ([source][mail]).
- A build that never started is noticed by the alert run, which then fails too. If GitHub skips every run of a day, there is no email. The
  app then shows the date of the older edition.

**The button.** On GitHub: Actions, Daily edition, Run workflow.

- `build` makes today's edition if it is missing. If it exists, Gemini isn't asked. After 1:30 PM it refuses, to save the next morning's
  requests, unless you tick `use_tomorrows_requests`. After 3 builds in one Gemini day it always refuses.
- `finish` makes missing audio and uploads again, without Gemini.

After 8:05 AM a run by hand also sends the day's alert, if none was handled yet.

## Adil's steps

Do them in this order. Never paste a key in chat.

1. **GitHub:** create an empty **private** repository and push the `master` branch. Add no card to the account.
2. **Google Cloud console**, project `almanac-ai-news`, IAM and admin, Service accounts. Create two accounts, each with one JSON key:
   - `almanac-hosting`, with the roles **Firebase Hosting Admin** and **API Keys Viewer**. Google says uploading with the Firebase tool
     needs both ([source][roles]).
   - `almanac-messaging`, with the role **Firebase Cloud Messaging API Admin**.

   If Google asks for billing or a card, stop there.
3. **GitHub**, the repository's Settings, Secrets and variables, Actions.

   | Kind | Name | What goes in it |
   |---|---|---|
   | Secret | `ALMANAC_LLM_API_KEY` | the Gemini key |
   | Secret | `FIREBASE_HOSTING_KEY` | the whole JSON file of `almanac-hosting` |
   | Secret | `FIREBASE_MESSAGING_KEY` | the whole JSON file of `almanac-messaging` |
   | Variable | `ALMANAC_LLM_MODEL` | the model's name, the same as in `.env` |

   Then delete the two downloaded JSON files. A key can always be replaced by a new one.
4. **Firebase console**, Hosting, the menu of the site, Release storage settings: keep 10 releases.
5. **GitHub**, your own Settings, Notifications, Actions: email for failed workflows.
6. **Laptop:** switch off the build and alert timers, if they are on. Two builds would share the 20 requests, and two alerts could go out.
   `systemctl --user disable --now almanac-build.timer almanac-alert.timer`
7. **First run**, between 6 AM and 1 PM, on a day without a laptop build: press the button with `start_fresh` ticked. Check the site,
   listen to a story, and write down how many minutes the run took. Alerts are paused for the first 4 days.
8. Press it again with nothing ticked. It should find the database and do nothing.
9. Say yes to the timer. Then the `# ` in front of the `schedule` lines in `daily.yml` is removed and pushed.

## Keys

- Each key is given only to the step that needs it. It is written to a file that only that step's user can read, is never printed, and is deleted when
  the step ends.
- Whoever can change the code in the repository can use the keys, so invite nobody.
- The existing `firebase-adminsdk` key would probably work for alerts, but it can also read and change much more, such as a future user database. Google's
  list for its role has the Hosting rights but not API Keys Viewer ([source][sdk]). Two small keys are safer.
- Every outside building block in the workflow has a fixed version, so it can't change on its own.

## Decisions for Adil

1. **GitHub's rules.** GitHub-hosted computers may only be used for "production, testing, deployment, or publication of the software project" in
   the repository, and not "as part of a serverless application" ([source][terms]). One short build a day for this app's own
   content looks like publication, but GitHub decides. If it disagrees, it can switch the runs off or restrict the account.
2. **At least 1 written story** to upload an edition. Suggested: 3, once an edition has 10.
3. **When to start the timer.**

## Not tested yet

- Any run on GitHub, including how fast it makes the audio.
- Whether news sites and Gemini answer GitHub's computers. Some sites block data centres, and then their stories would have only a headline or be missing.
- Uploading with a key instead of `firebase login`, and whether the two roles are enough.
- GitHub's real delays in the early morning.

Later: the database grows a little every day and nothing removes old items. The run warns when a saved copy passes 6 MB.

[billing]: https://docs.github.com/en/billing/concepts/product-billing/github-actions
[price]: https://docs.github.com/en/billing/reference/actions-runner-pricing
[runners]: https://docs.github.com/en/actions/reference/runners/github-hosted-runners
[cache]: https://docs.github.com/en/actions/reference/workflows-and-actions/dependency-caching
[events]: https://docs.github.com/en/actions/reference/workflows-and-actions/events-that-trigger-workflows#schedule
[mail]: https://docs.github.com/en/actions/concepts/workflows-and-actions/notifications-for-workflow-runs
[terms]: https://docs.github.com/en/site-policy/github-terms/github-terms-for-additional-products-and-features#actions
[hosting]: https://firebase.google.com/docs/hosting/usage-quotas-pricing
[roles]: https://firebase.google.com/docs/projects/iam/roles-predefined-product
[sdk]: https://docs.cloud.google.com/iam/docs/roles-permissions/firebase
[gemini]: https://ai.google.dev/gemini-api/docs/rate-limits
