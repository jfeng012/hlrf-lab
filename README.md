# HLRF: understand a paper in five minutes

HLRF turns a research paper into something you can get through quickly. It writes plain-language notes over the original PDF, answers your questions about any passage, quizzes you, and finds new papers for you each day.

It runs on your own computer. You open it in your browser at http://localhost:8000.

## What you need

- **[uv](https://docs.astral.sh/uv/getting-started/installation/)**, which installs Python and the app's packages for you.
- **An Anthropic API key** from [console.anthropic.com](https://console.anthropic.com/). The app calls Claude for every note, answer and quiz, and the cost goes on this key.
- Optional: **Chrome and [Node](https://nodejs.org/)**, only if you want the "Save this paper" browser button.

You don't need Claude Code or a GitHub account.

## Set it up (once)

1. Get the code: download and unzip it, or `git clone` it.
2. In a terminal, go to the `backend` folder and copy the settings file:
   ```sh
   cd backend
   cp .env.example .env
   ```
3. Open `backend/.env` in a text editor and put your key after `ANTHROPIC_API_KEY=`.
4. Install everything:
   ```sh
   uv sync --extra claude-code
   ```

## Start it (each time)

From the `backend` folder:

```sh
uv run --extra claude-code uvicorn app.main:app
```

Then open **http://localhost:8000** in your browser. Leave the terminal open while you use the app. Press Ctrl+C there to stop it.

Your papers and progress are saved on your computer in `backend/papers.db`.

## How to use it

**Add a paper.** On the **Library** tab, paste a link (arXiv, DOI, PubMed, a journal page or a PDF link) or drop a PDF on the box. If a site blocks downloads, download the PDF yourself and add it together with its link.

**Read it.** Click **Learn**. Each paragraph gets handwritten-style notes on top of the PDF, written as you scroll.
- Pick who the notes are for: **Outreach** (anyone), **Technical** or **Expert**.
- **Show originals** switches the notes off. The switch on each note flips just that one.
- Highlight any text and click **Ask** to ask the tutor about it.

<img src="docs/images/notes.png" alt="Notes over the AlphaFold paper" width="760">

**Sum it up.** When you've read it, click **Done? Make graphical abstract & cards** for a one-slide summary and cards with the TL;DR, the logic, the evidence and the caveats.

<img src="docs/images/abstract.png" alt="Graphical abstract" width="760">

**Test yourself.** Click **Quiz me ✦**. **Show me the proof** jumps to the paragraph behind each answer. The **Revision** tab brings questions back on a spaced-repetition schedule, with XP and a daily streak.

<img src="docs/images/quiz.png" alt="A revision quiz" width="760">

**Check the paper.** **Run paper2agent review** has an AI agent read the paper and its code, then pin **Data**, **Concern** and **Method** cards on each figure. Choose a *quick* review (5 to 15 minutes). A *full* review re-runs the authors' code and needs the paper2agent skill installed.

<img src="docs/images/figures.png" alt="Figure notes and review pins" width="760">

**Find new papers.** The **For you** tab lists each day's new papers, ranked by what you like. Open **Sources** to choose arXiv categories, bioRxiv subjects, PubMed searches (such as `BACH1`) and journals (Nature, Science, Cell, NEJM and others), or paste any journal's RSS link. **Add to library**, **More like this** and **Not for me** teach the ranking what you like.

**My learning** shows what the app has learned about you; the notes, tutor and quizzes adapt to it.

## Optional: the Chrome button

To save papers from any page with one click:

```sh
cd extension
npm install
npm run build
```

Open `chrome://extensions`, turn on **Developer mode**, click **Load unpacked** and choose the `extension` folder. On a paper's page, click the HLRF icon, then **Save this paper**. The app must be running.

## If something goes wrong

- **"Is the backend running?"** Start it again with the command above, from the `backend` folder.
- **Claude errors**: check the key in `backend/.env`, then restart the app.
- **Always include `--extra claude-code`** in `uv sync` and `uv run`. Without it, the paper review stops working.

Every setting is listed in `backend/.env.example`, and each feature's code is described in [docs/features.md](docs/features.md).

The handwriting font is [xkcd-script](https://github.com/ipython/xkcd-font) (CC BY-NC 3.0). The note style is inspired by [Claire Lamman's annotated papers](https://clairelamman.com/paper_summaries.html).
