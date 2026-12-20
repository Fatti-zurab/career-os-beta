# Outreach style: email and LinkedIn

Read this before writing any outreach, first email or follow-up, and read `plan_b/voice_profile.md` with it. Then run `python3 plan_b/lint_outreach.py <file>` on what you wrote and fix every FAIL.

Where it comes from:
- The `cold-email` and `copy-editing` skills from github.com/coreyhaines31/marketingskills (MIT licence). A full copy is in `plan_b/skills/marketingskills/`. Open `cold-email/references/` for more detail on follow-ups, LinkedIn or subject lines.
- The `calibrate-voice` and `draft-outreach` skills from github.com/xx254/linkedin_skills. That repo has no licence file, so its rules are restated here in our own words instead of being copied.

Who is writing: the sender, writing one to one to startup founders from their own email address. They offer a small piece of real work and ask about a role or project.

What we left out of the source skills, and why:
- Sending domains, warm-up, open tracking, opt-out lines and postal addresses. Those are for bulk sales sequences, and these are a few personal emails a day.
- Sending and automation tools (Instantly, HeyReach, LinkedNav). LinkedIn stays manual.

## 1. First email

Shape, in about four sentences:
1. **Observation.** One specific, checkable thing about them from the research: a launch, an open role, what the new money is for, or a founder's post. No praise. Test it by deleting the line: if the email still makes sense, the observation is not doing its job.
2. **The work.** One concrete, small piece of work tied to that observation. Pick the strongest one. Do not list two or three.
3. **Proof.** One fact from the fact bank, the one closest to the work. One fact, not two.
4. **Ask.** One easy question that can be answered in one line, for example:
   - "Want me to send it?"
   - "Should I send the first 10?"
   - "Is the internship open to a student in India?"
   
   Add availability in a few words only if there is room.

Hard rules (the checker enforces these):
- Body of 45 to 90 words, not counting the greeting and signature. Aim for 60 to 80.
- Subject of 2 to 5 words, lower case except names, about their thing. Examples: "bolna call scorecard", "visa questions in ai search". Do not put his name, "internship", "Re:" or "Fwd:" in it.
- No meeting or call ask in a first email: no "15-minute call", "quick call", "chat next week" or "hop on". The call comes after they say yes.
- At most one question mark.
- No dashes of any kind (— – or a spaced hyphen). No exclamation marks. No lists.
- No sentence over 30 words. Aim for 25 or fewer.
- No links in the body. The LinkedIn link in the signature is enough.
- None of the banned phrases in section 5.

Proof samples:
- If a proof PDF is already built, attach it. Say in one clause what is in it, then ask "Useful?" or the role question.
- If it is not built, offer it ("I can send the first 10 rows this week. Want them?") and build it only when they say yes.
- Size every offer so it can be delivered in one or two days.
- Never claim work is started or finished when it is not.

## 2. Follow-ups

Write follow-ups only for emails marked as sent. Reply in the same thread. Each follow-up must stand alone and add one new thing.
- **Follow-up 1 (day 4 or 5), 60 words or fewer.** A new angle with something concrete: the first 3 to 5 rows, one finding, or one fix from the offered work. End with one easy question.
- **Follow-up 2 (day 10 to 12, the last), 50 words or fewer.** Give one more useful thing, then close politely: say this is the last note for now, and leave the door open. Do not write to that company again after this.
- Never write "just checking in", "following up", "bumping this", "did you see my last email" or "I never heard back".
- If they reply on any channel, stop every other channel.
- Best sending window: Tuesday to Thursday, 9 to 11 am in their time zone. Put this in the digest so you can schedule the send.

## 3. LinkedIn (always sent manually)

A free LinkedIn account allows a personal note on only about 5 connection requests a month, each up to 200 characters. Premium removes that cap.

So:
- **Requests without a note** go to most founders, after you have viewed their profile and followed them, or left a real comment on a recent post.
- **Requests with a note** are kept for the best targets that have no email address.

For each company, write three short texts:
- `li_note`, 200 characters or fewer: the reason for connecting and nothing else. No pitch and no ask.
- `li_msg1`, sent after they accept, 200 characters or fewer: thanks, refer to the reason, and one easy question about their work. No pitch: do not mention an internship, CV or role.
- `li_msg2`, sent 3 to 5 days later, 400 characters or fewer: the offer from the email in short form, with one easy question. When the founder has no email address, this is the main pitch.

Stop after three LinkedIn messages without a reply.

Sequencing:
- If there is an email, send it first.
- Send the LinkedIn request 2 days later.
- Send `li_msg1` after acceptance.
- Send follow-up 1 by email.

Limits:
- No more than 10 requests a day.
- Withdraw requests still pending after 3 weeks.
- Only send a request when there is a real reason, so that more than 30% get accepted.

## 4. Edit pass (run on every draft before the fact check)

Go through the draft in this order:
1. **Clarity.** Each sentence makes one point. No undefined jargon.
2. **Voice.** It matches `voice_profile.md`. It sounds like a peer: no flattery and no bragging.
3. **So what.** The work clearly matters to them. Connect it to their launch, role or goal.
4. **Prove it.** Every claim about the sender is in the fact bank, and every claim about the company is in the research notes with a source. If something is missing, write `[NEED: ...]` and drop the claim. Never invent it.
5. **Specific.** Numbers, names and deliverables replace vague words like improve, help, optimise or support.
6. **Easy yes.** The ask can be answered in one line and costs them nothing.

Then remove these AI tells:
- Contrast reveals: "it's not X, it's Y", "not just X but Y".
- Negation lists: "no X, no Y, no Z".
- Trailing extra clauses after a comma.
- Self-answered questions and colon reveals.
- Stock openers.

Finally, apply the leave-alone test: undo any change you cannot give a reason for.

## 5. Banned phrases

These are checked automatically:
- I hope this / hope you're well / finds you well
- I came across / my name is / I am writing to
- reaching out / I wanted to
- just checking / following up / bumping / circle back / touch base
- leverage / synergy / best-in-class / cutting-edge / innovative / game-changer / seamless / robust / delve
- passionate / excited to / thrilled / would love to
- quick question / here's the thing / I'll be honest / unlock
- in today's / pick your brain / thanks in advance / looking forward to hearing
- impressed by / admire / resonate

## 6. What the daily run saves for each company

Add these fields to the record in `plan_b/work/outreach.json`:
- `subject`, `body`
- `li_note`, `li_msg1`, `li_msg2`
- `linkedin` (the founder's public profile URL, only if found with a source)
- `send_window` (for example "Tue to Thu, 9 to 11 am IST")

Also write a copy of the LinkedIn fields to `plan_b/work/linkedin.json`, keyed by company, so the board shows them on each card.
