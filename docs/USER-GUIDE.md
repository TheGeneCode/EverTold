# Evertold user guide

This guide is for you if you run Evertold for your family and will teach a parent or
grandparent to use it. You are the **Steward**: you set things up, add people and fix
problems. Your parent is a **Journaler**: they answer questions and write their memories.
The rest of the family are **Viewers**: they read what is shared with them and ask questions
back. Nobody but you ever types a password, and nobody but you ever sees an admin screen.

If you are installing Evertold for the first time, start with the
[deploy guide](ops/DEPLOY.md). Come back here once the app opens in a browser.

## The three roles

- **Steward.** You look after the family. You add people, hand out their links, choose who
  reads what, and keep the backups healthy. The screens call you the "helper". You sign in
  with a name and password.
- **Journaler.** The person whose stories you want to keep. Each Journaler has one journal.
  The app gives them questions to answer, but they can write about anything.
- **Viewer.** A family member who reads one or more journals. A Viewer can react to an
  entry, ask the Journaler a question, and search what they can read.

One person can hold more than one role. You will usually be a Viewer too, and you can give
yourself a journal of your own. A Journaler can also read someone else's journal. When a
person does more than one thing, their page has a **Which app opens first** setting. It
decides what they see when they tap the icon on their phone.

## First run: become the Steward

Open your server's address in a browser. A fresh Evertold shows **Welcome to Evertold** and
asks for a **setup code**. The code proves you are the person who installed it.

Where to find the code:

- **In the server log.** Evertold prints it every time it starts, until a Steward exists.
  From the folder holding `docker-compose.yml`, run `docker compose logs app` and look for
  the line that says `Setup code:`. The [deploy guide](ops/DEPLOY.md) shows the longer
  command for a production install.
- **Or choose it yourself.** Set `EVERTOLD_SETUP_CODE` before the first start. It needs at
  least 12 letters or digits. See [Core and storage](CONFIGURATION.md#core-and-storage).

Then type your name, choose a password of at least 12 characters, and add your email if you
have one. Your email is what lets you reset a forgotten password later, so add it. Tap
**Create my account**. You land on **Your family**, and the setup screen is gone for good.

## Add a Journaler and get them signed in

On **Your family**, tap **Add someone who writes**. Type their name (email is optional) and
tap **Create and make a link**.

<img src="images/steward-people.png" alt="The Steward's Your family screen listing Harold Hale, Marjorie Hale, Alan Hale and Dana Kim with how each person reads or writes and whether their link is used" width="640">

The next screen shows their **claim link** and a QR code. It shows them **once**. For safety
Evertold does not keep the link, so copy it now. Send it however you normally talk: a text,
a chat message, or **Email them the link** if email is set up. Or let them scan the code
with their phone's camera.

Things to know about the link:

- It works once, and it stops working after two weeks if nobody opens it.
- If it is lost, open their page and tap **Make a new link**. The old one stops working.
- Opening it signs that phone in. There is one tap, and there is no password, ever. They
  land on a welcome screen and can start writing straight away.

**Why they never get signed out.** An elder should never meet a login screen. A Journaler's
or Viewer's phone stays signed in for about 13 months after it was last used, and every use
starts that clock again. In practice, a phone that is used stays signed in. Your own sign-in
is shorter, because you can always type your password again.

If a phone ever does lose its sign-in, it shows **This device needs a new link** and a
button to ask you for one. It never shows a password box. Send them a new link.

**Devices.** Their page lists every phone or computer they have signed in on. Tap **Sign
this device out** if a phone is lost or sold. It takes effect straight away, and that phone
needs a new link to get back in.

## Put Evertold on the phone

Do this once, with them, on their phone. Installed, Evertold sits on the home screen like
any other app. They tap a picture, not a web address. It also keeps their writing on the
phone far more reliably. An iPhone may clear a website's saved data after about a week
without a visit. An installed app keeps it.

- **iPhone or iPad.** Open their link in **Safari**. Chrome on an iPhone cannot do this.
  Tap the Share button (a square with an arrow pointing up), scroll down, tap **Add to Home
  Screen**, then **Add**. From now on, open it from the new icon.
- **Android.** Open their link in Chrome. Tap the three dots, then **Install app** or **Add
  to Home screen**.
- **A computer.** In Chrome or Edge, click the install icon at the right of the address bar.

If there is no address bar when it opens from the icon, it is installed. The same steps are
on your screen **Put it on their phone** (your server's address followed by
`/admin/install`).

Installing needs **https**. The one exception is `localhost` on the server itself, which is
only useful for testing.

## What the Journaler sees

Their app has a bottom bar with word labels: **Home**, **Write**, **Questions** and **My
Journal**. A Journaler who also reads someone else's journal gets a fifth tab, **Family**.
A search button sits at the top. **Settings** holds text size, **About you**, the trash and
email choices. At the foot of the screen there is always **Need help? Call** followed by
your name.

<img src="images/journaler-today.png" alt="Today's question on a phone: &quot;What did the kitchen in Dayton smell like on a Sunday?&quot; with a large Answer it button and Skip and Save for later below" width="300">

**Today's question.** Home shows one question at a time, never a list to work through. The
big button is **Answer it**. Under it are **Skip**, **Save for later** and **A different
question, please**. There is also a **Write something** button for any memory at all.

**Writing.** Answering opens the writing screen with the question above the title. The
title is optional. Under the story they can say **When did this happen?** in whatever way
they remember: *I'm not sure*, a particular day, a year, between two years, or a time in
their life.

**Autosave.** There is no Save-before-you-leave and no "unsaved changes" warning, anywhere.
After a short pause in typing, the story saves itself, and a small chip says **Saving…** then
**Safe ✓**. It also saves when they switch apps or leave the screen. If they come back to
**Write** with a story unfinished, Evertold opens that story again rather than a blank
page. **Start a new story instead** is there if they want a fresh one.

When they tap **Save**, the story is shared with the family and the screen says so: *Saved.
Your family can read this.* One tap underneath, **Keep this private**, changes that.

**Changing a story.** Each story in **My Journal** has two links: **Read** opens it, and
**Change this** goes straight to the writing screen. The reading screen has a **Change this**
button too.

<img src="images/journaler-write.png" alt="The writing screen on a phone with a Your story box holding two sentences about walking to the lake, and a Safe check mark above" width="300">

**No signal.** Everything keeps working. The chip says **Saved on this device — will be safe
when online**, and the story reaches your server later. If one story was changed on two
devices meanwhile, nothing is overwritten: they see **Two versions of this story** and keep
either or both.

**Photos.** **Add a photo** attaches pictures to a story. The phone shrinks them before they
are sent. They can add words under each photo, and search finds those words. If a photo
carries a date, Evertold offers to use it as the memory's date.

**Voice.** Unless you have switched recording off, the writing screen has **Record your
answer**. If you have also set up transcription, the words appear under the recording a little later.
They can fix them, and **Add these words to my memory** puts them into the story. Nothing is
added to the story without that tap.

**A family question.** When a Viewer asks something, it waits on the **Questions** tab. The
tab shows a count, and each question says who asked it. Their own questions can go there
too, from the box at the bottom.

**About you.** In Settings, **About you** asks five gentle questions: when they were born,
where they grew up, who they married, their brothers and sisters, and their children. Every
one can be skipped. The answers make later questions personal (see
[Questions and life facts](#questions-and-life-facts)).

**The trash.** A story moves to the trash from its reading screen, well away from the button
that changes it. There is no "are you sure?" step, because the trash is the undo. Settings,
then **Open the trash**, then **Put this back** returns it exactly as it was.

**Larger text.** Settings has a **Normal** / **Larger** switch for that phone.

## Who can read what

Who reads a story is decided by **groups**. Evertold's documents call a group an
*audience*; the screens always say "group". You manage them on **Groups**.

- **The standing group.** Each journal has one group that new stories go to automatically.
  Set it under **Who sees new stories by default**. Until you choose one, every story stays
  visible to the Journaler alone, and the screen warns you.
- **Per-entry choice.** On any story the Journaler can tap **Keep this private**, or open
  **Choose who can see this** and pick: everyone who normally reads the journal, only me, or
  only the people I pick. Picking nobody is treated as private, and the screen says so.
- **Answers to a private question.** If a Viewer asked "just between us", the answer starts
  out shared with that Viewer alone. The writing screen says so before they save, and they
  can widen it.
- **Private means private.** As Steward, you cannot read a private story or an unfinished
  draft anywhere in the app. The one exception is a full export of a journal, which includes
  every story, private ones and the trash too. That is what keeps the family's archive
  complete.

## Invite family as Viewers

On **Your family**, tap **Add someone who reads**. Choose whose journal they can read and
which group they are in, then hand over their link the same way as a Journaler's. Later, on
their page, **Give them another journal to read** adds more journals.

Viewers get the same large, simple layout as the Journaler. Their bottom bar has **Home**,
the Journaler's journal, **Search** and **Ask**.

<img src="images/viewer-reading.png" alt="A Viewer reading Marjorie Hale's answer to a question, with Print this memory, reaction buttons and an Ask Marjorie Hale about this button" width="640">

- **Home** reads like a letter: "Mary wrote: The wedding", newest first. New stories carry a
  **New** label.
- **Reading.** A story opens as it was written, with the question that sparked it above the
  title. A row of emoji lets them say they read it. The Journaler sees it as a sentence, such
  as "Jill sent a heart".
- **Asking a follow-up.** Under a story, **Ask Mary about this** opens a box right there.
  They choose who can see the question: everyone who reads the journal, so nobody asks it
  twice, or just the two of them. They can change or remove a question until it is answered.
  **Ask** lists every question they have asked and what became of it.
- **What is new.** A bell at the top tells them when a question they asked has an answer they
  are allowed to read. An answer they may not read is never mentioned.
- **Search** finds stories by a name, a place or a few words, including words under photos
  and in recordings. With no signal it searches what is saved on the phone.

## Questions and life facts

Evertold comes with a library of questions. Questions the family writes, including yours,
go to the top of the pile, above the library.

**Personal questions.** A question can fill itself in from a journal's life facts: names,
places and years. Open a person's page, then **Life details**, to add or correct them. The
Journaler can fill in the same things themselves under **About you**. If a family member
suggests a detail, it waits under **Suggested by the family** and changes nothing until you
tap **Confirm**.

**Writing one.** Open a person's page, then **Questions & cadence**. Above the box, buttons
insert things like "where they grew up" or "for each of their brothers and sisters…". A
preview underneath shows the finished question as you type, so you never have to guess. If
the question becomes one per person, the preview lists them all and the button says how
many: **Add all 4 questions**. The preview works offline; adding a question like that needs
a connection.

**Cadence.** On the same screen, **How often to ask** offers every day, every few days, once
a week, or never (only when they ask for one). Choose their timezone so the question
arrives at a sensible hour. You can also move the family's questions up and down, or tap
**Remove this Question**, which moves it to the trash.

## Email

Email is optional. Every screen works without it: you hand links over yourself, and a
forgotten password uses the server command in
[Locked out of the Steward account](#locked-out-of-the-steward-account).

To turn it on, whoever runs your server sets `EVERTOLD_SMTP_HOST` and its companions. See
[Email](CONFIGURATION.md#email). Once it works, Evertold can send:

- a note to a Journaler when a new question is ready;
- a note to a Journaler when someone in the family asks them a question;
- a weekly summary of new stories to each Viewer (never an empty one);
- a note to a Viewer when a question they asked has an answer they may read;
- a claim link, when you tap **Email them the link**;
- a password-reset link to you.

Each person chooses in Settings, under **Keeping in touch**, and you see the same choices on
their page. Reminder emails carry an unsubscribe link that needs no sign-in. The **Email**
screen shows what is waiting, sent, or undelivered, with **Try again**.

## Voice and transcription

On **Voice answers** (your server's address followed by `/admin/voice`) there are two
switches:

- **Let people record their answers** adds the **Record your answer** button.
- **Write down what's said in recordings** turns speech into words people can read and
  search.

Both start switched on. Recording works on its own. Writing down the words needs a helper program, which can
run on your server or on a Windows PC with an NVIDIA graphics card. A PC writes the words down when
it is on, plugged in, signed in and not busy. Not every home has a computer that can do this, and
that is fine: recording works without it. Setting it up is in
[Voice transcription](ops/TRANSCRIPTION.md). Turning either switch off never removes recordings
already made.

The same screen shows when the helper program last checked in and how many recordings are
waiting. If it says that no helper program is running, the recordings are safe: they are written
down once it runs again.

## Backups

The family's memories live in one file on your server. **Set up backups before you invite
anyone.** The steps are in [Backups](ops/BACKUPS.md).

Once they run, the **Backups** screen shows how the two copies are doing: the continuous
copy (refreshed every few minutes) and the off-site backup (expected every night). When all
is well it says *Backups are healthy — nothing for you to do.* When one falls behind it
says which, and what to check. Every few months, practise restoring a backup; the screen
links the checklist.

## Export, import and the print keepsake

**Export.** A family must always be able to walk away with everything. The Journaler can tap
**Download my journal** in Settings. You can export any journal from its row on **Your
family**. Either way you get one file with every memory in it, and you can limit it to a
year range or a time of life. Your copy as Steward also includes drafts and the trash.

**Import.** **Import an archive** takes a file exported from Evertold, such as a backup or a
relative's copy. It shows what it would do before anything changes. For each person in the
file you say whether they are already here, should be added, or left out. Nothing is
overwritten: where the two disagree, both versions are kept.

**The print keepsake.** Every reading screen has **Print this memory** and **Save this memory
as a file**. The printed page shows only the memory itself, in a large, easy typeface, with
its question and date above it.

## Removing someone, and the trash

On a person's page, **Take them out of the family** stops them opening Evertold and takes
their name off every list. Their devices are signed out. If they write a journal, the screen
warns you first: the questions stop and the journal disappears from everyone's view. It
offers **Save a copy of this journal first**. Nothing anyone wrote is deleted.

Removed people wait under **People you took out** at the foot of **Your family**. **Put them
back** returns the same journals and the same groups. Send them a new link, and choose a
question schedule again if they write.

**Nothing is hard-deleted.** Stories, photos, recordings, questions and life details all go
to a trash instead. Evertold keeps trash for at least 30 days, and in this version nothing
ever empties it, so anything in it can still be put back. The one exception: deleting a
**group** on the Groups screen cannot be undone. The stories stay, but anything shared only
through that group stops being shared.

## Locked out of the Steward account

**First, try email.** On the sign-in screen, tap **Forgot your password?** and type your
name. If your account has an email on file and email is set up, a reset link arrives within
a few minutes. It works once. Setting the new password signs out every other device you
were signed in on.

**No email, or it is not arriving?** Someone with access to your server can set a new
password directly. Replace `Sam` with the Steward's name exactly as it appears in Evertold,
and `YOUR_NEW_PASSWORD` with a new password of at least 12 characters.

If you run Evertold with Docker Compose, run this from the folder holding
`docker-compose.yml`:

```sh
docker compose exec -u evertold app python -c "
from evertold.auth.passwords import hash_password
from evertold.db import session_scope
from evertold.models import Person
with session_scope() as s:
    p = s.query(Person).filter_by(display_name='Sam').one()
    p.password_hash = hash_password('YOUR_NEW_PASSWORD')
    s.commit()
"
```

Keep `-u evertold`: it runs the command as the app's own user. On a production install, add
the same `-f` options as your other compose commands ([deploy guide](ops/DEPLOY.md)).

If you run Evertold from a source checkout instead, run this from the top of the checkout:

```sh
cd backend && uv run python -c "
from evertold.auth.passwords import hash_password
from evertold.db import session_scope
from evertold.models import Person
with session_scope() as s:
    p = s.query(Person).filter_by(display_name='Sam').one()
    p.password_hash = hash_password('YOUR_NEW_PASSWORD')
    s.commit()
"
```

Then sign in with the new password.

## Getting help

Every Journaler and Viewer screen ends with **Need help? Call** and your name. When a phone
number is on file for you it is a link that dials you; otherwise it reads **Need help? Ask**
and your name. Your number is only shown on devices that have signed in to your server
before.

**About Evertold**, in Settings (or your server's address followed by
`/about-evertold`), shows the version you are running, the licence, and a link to the source
code. Quote the version when you ask for help or report a problem.
