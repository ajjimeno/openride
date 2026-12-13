# Contributing to openride

Thanks for helping! Bug reports, ideas and pull requests are welcome.

openride is released under the [PolyForm Noncommercial License 1.0.0](LICENSE), and commercial
licenses are offered separately (see [COMMERCIAL.md](COMMERCIAL.md)). To keep that possible, every
contributor agrees to the Contributor License Agreement below before their first pull request is
merged.

## How to agree

Add this line to the description of your first pull request, using your real name:

> I have read and agree to the openride Contributor License Agreement, version 1.0.
> — Your Name, GitHub @your-login

If you contribute on behalf of an employer, make sure you are allowed to, or ask your employer to
contact the maintainers first.

## Before you send a pull request

- Run the tests: `python -m pytest -q` and `python scripts/smoke_browser.py`. GitHub Actions is
  off, so local runs are what counts.
- Keep changes focused, and describe what you changed and why.
- Add a changelog entry: `changes/<branch>.md` (see [changes/README.md](changes/README.md)).
  The tests fail on a branch that changes the app without one.
- Don't commit secrets: no API keys or tokens.

---

## openride Contributor License Agreement, version 1.0

This agreement is between you ("You") and Antonio Jimeno Yepes and Maika Vicente Navarro
(together, "the Maintainers"), the copyright holders of openride. It covers anything You submit to
the project, such as code, documentation, assets or data. Each such submission is a "Contribution".

1. **Copyright license.** You grant the Maintainers, jointly and each of them, and anyone the
   Maintainers license openride to, a perpetual, worldwide, non-exclusive, royalty-free,
   irrevocable license to:
   - use, copy, modify, publicly display and distribute Your Contributions;
   - sublicense them, including under the PolyForm Noncommercial License, under commercial
     licenses, or under any other license.

   **Relicensing.** The Maintainers may relicense Your Contributions in the future. You keep your
   own copyright in your Contributions and may use them however you like.

2. **Patent license.** You grant the same parties a perpetual, worldwide, non-exclusive,
   royalty-free, irrevocable license to any patent claims You can license that are necessarily
   infringed by Your Contribution, alone or combined with openride. This license covers making,
   using, selling, offering for sale, importing and otherwise transferring the Contribution.

3. **Your promises.** You confirm that:
   - each Contribution is your original work, or you have the right to submit it under these
     terms;
   - if your employer has rights to your work, it has allowed you to make the Contribution;
   - to your knowledge, the Contribution does not infringe anyone else's rights.

   **Third-party material.** If any part of a Contribution is not your own work, say so, together
   with its license, when You submit it.

4. **No obligation.** The Maintainers do not have to use any Contribution.

5. **No warranty.** Contributions are provided "as is", without warranty of any kind, except for
   the promises in section 3.

6. **Successors.** The Maintainers may transfer the rights under this agreement to a successor,
   for example a company or foundation that takes over openride.
