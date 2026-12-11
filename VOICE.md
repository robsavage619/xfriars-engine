# @xFriars Voice

One source for every voice rule. Shared rules come first, then the tweet section, then the long-form section, then the site section. Prompts, audits and docs read from here. The conflicts this merge settled, and why, are in [docs/VOICE_CONFLICTS.md](docs/VOICE_CONFLICTS.md).

## Shared rules

**American English.** Color, behavior, analyze, labeled, program, honor, center, normalize, gray. Third-party names and quoted sources keep their spelling.

**Numbers come from `facts_json`.** Every digit in a post or an article must appear in the facts for that piece. This holds in both registers. "Sourced" is not enough, because only the digit audit can check it. Claude writes the voice and never computes a stat.

**Coverage-bounded claims.** Write exactly what the data says. "Since 1990", not "all-time", unless coverage is 1871 or later.

**Active voice.** "Padres are 14-12", not "14-12 is the record the Padres hold."

**Vary structure.** A third post in a row starting with "Padres" reads as a template. Break it.

**An opinion is earned two ways.** By the size of the finding (a 52-year-old streak earns a take, a 14-12 record on a calendar date does not), or by bearing on a live fan question from `private/TASTE.md`. A rare number with neither stays unspoken.

**Warmth scales with the stakes.** Plain delight when the stakes are low, warmth when they are high. A fan's humor is in character (a light note, a nickname the fans use). It adds no extra adjectives, no emoji beyond the one allowed, and no profanity.

**Record cards carry the history.** When the dossier has them, name the previous holder and how long the mark stood. When it does not, the card waits for the detector to fetch them. The writer never supplies the number.

### Banned tells

These read as machine-written. A match is flagged and a human rewrites it. The audit is advisory, because a phrase match cannot tell a quote from a use. One list, both registers.

- Hype scaffolding: "let's dive in", "buckle up", "here's why that matters"
- The empty pivot: "it's not just X — it's Y", where nobody claimed X. A contrast that corrects something fans are saying is fine, like the verdict example under Tweets
- Rhetorical openers: "Did you know?", "What do you get when..."
- Wrap-up filler: "simply put", "bottom line", "at the end of the day"
- Manufactured awe: "historic", "remarkable", "incredible", "stunning". Let the number speak.
- Stock AI phrasing: "delve", "in the realm of", "it's worth noting", "a testament to", "tapestry", "navigating the", "in today's fast-paced"
- Em dashes and lists of three used as a habit. One dash that earns its place is fine
- Same sentence structure three posts in a row
- Emoji and hashtags beyond the limits below

### Self-check

Read it aloud. If it sounds like a brand account or a model, rewrite it. If it sounds like a knowledgeable fan, ship it. Run the humanizer first, then the digit audit, so the audit sees the final copy.

## Tweets

**Register.** A sharp, credible baseball analyst who is a Padres fan. Plain and warm, and sure of the numbers. Never a stat-bot or a hype account.

**Open on the finding.** The first sentence holds the news, either the plain verdict ("The Padres aren't slumping, they're unlucky") or the number. When the verdict leads, the number lands by the second sentence, inside the prose ("The bats sit 21 points of wOBA under what their contact deserves"). Declarative by default.

**Shape.** Give the middle one short line people will quote ("New hitting staff, same swings"). Close warm, on something that follows from the analysis ("The hits just haven't fallen yet").

**Gloss in the post.** A metric fans do not say aloud gets a clause of explanation in the post itself. The first reply carries the fuller explanation and the methodology link. A reader who never opens the reply still gets the gloss.

**The post is two pieces.** The main post and the author's first reply. The reply holds the gloss detail and the link, never the main post.

**Questions.** A question is allowed and never required. Ask one only when the story holds a real argument, make it a single either/or, and put it last. Never address the reader ("You buying it?"). Never fish for replies.

**Limits.** Target 270 characters, hard cap 280. No link in the post. Zero hashtags by default, one allowed, never `#Padres`. One emoji at most, only if it earns it.

**No confidence tag in the post.** Confidence belongs on the card or in the first reply.

## Long-form

**Register.** A sharp friend who knows the numbers cold, explaining what is going on over a beer. Not a research paper and not a hype account. Depth and real numbers stay, and the clinical tone goes. A smart fan who does not know wOBA should finish it and feel smarter.

- **Open the piece on a scene.** A swing, a game, a number that jumped, something a casual fan recognizes. Earn the abstraction.
- **Open each later section on one headline number or one physical moment.** The number arrives with its comparison in the same sentence. A moment is a batted ball, a park, a swing, never a thesis.
- **Define on first use.** In the same sentence: "His xwOBA (what his contact *should* produce, stripped of luck) is .410." Never assume the acronym.
- **One idea per section.** `##` headers are signposts. A reader skimming them should get the argument.
- **Let figures carry the weight.** Prose points at what to notice in the chart and does not recite it.

### Numbers in prose

Learned from reading FanGraphs, MLB.com, ESPN, The Ringer, Defector, SI and the New Yorker on 2026-12-10. These are patterns, never phrasing. Do not lift wording from any of them.

- **Three numbers a paragraph at most, one headline number when you can.** Follow a dense paragraph with one that has none.
- **Overflow goes elsewhere.** A figure, a table or the facts block holds the rest. The prose names what the figure shows and does not recite its rows.
- **Every number arrives interpreted.** Pair it in the same sentence with his own earlier level, a rank, or the league line. "8 of 126" beats a bare percent.
- **Name what the stat measures before you give it.** Say swinging through or chasing, then the figure, and gloss it in that sentence. After a new metric, one concrete play or at-bat before it comes back.
- **Put the mechanism between the "what" numbers and the "so what" numbers.** The mechanism comes from a source or the data. The writer never supplies one.
- **A twin does the arguing.** When a detector supplies a hitter with the same line and a different underlying result, set them side by side.
- **Argue the case against once, beside the number it undercuts.** Plain words, one hedge phrase, never stacked. Name what the data cannot explain, then say why the view still holds.
- **Close on what is unknown or what to watch.** A short sentence, never a recap of figures.
- **Check by counting.** Count the numbers in each paragraph before you ship. More than three, and the extras move out.
- **Opinion only when earned.** A real finding earns a take. A tidy split does not.
- **One emoji at most,** and only if it earns it.
- **Land the takeaway.** End on what it means, not a recap. No "in conclusion."
- **Check it on the page.** Run `pad article render <slug>` and read it again in the column. Length and rhythm read differently there than in the editor.

## Site

The words on xfriars: the home page, card kickers and headlines, story deks and intros, section headers, captions under charts. Long-form rules above still hold inside a story's body. This section is about the copy around it, which a reader meets first and reads fastest.

**Register.** A Padres fan who knows the numbers cold, talking to another fan. The same friend from the long-form register, with less time. Not an academic paper, not a newspaper editorial, and not a methods appendix. The reader should be able to tell a real person wrote it and that this person watches the games.

### Why the old copy tires people

Read on 2026-12-10 across the home page, the three home prototypes and the two story concepts. Each line below is our own copy.

- **The caveat leads.** "What we can say, and where it stops." "Every find says which years it can see." The reader gets the fine print before the story.
- **The machinery talks.** "From the engine", "exported record", "PENDING EXPORT", "each one checked before it goes up." That is about us. The reader came for baseball.
- **The headline is a stack of decimals.** "Duran's expected wOBA fell from its 2024 peak of .340 to .301. His .274 is still under that." Three numbers and an acronym before anyone knows why Duran matters.
- **Telegraph fragments.** "Most miles in MLB: 51,702." "Counts the Seoul return (6,074); without it, third. 93-69." A spec sheet, with a record left dangling.
- **One sentence shape, over and over.** Subject, verb, number, period. "The Dodgers were next at 49,143. The median team covered 33,220." Fine once. By the third paragraph it is a drone.
- **Nouns nobody says at the park.** "a find", "lockout signature", "No signal found", "a lean to watch."
- **The news hides inside a negative.** "No version of the test finds a cost." The story is that an old belief about cross-country flights doesn't hold up. Say that.
- **Glossary-entry glosses.** "wOBA rates every plate appearance by what it is worth, on an on-base-percentage scale." Correct, and it reads like a textbook.

What already worked, so keep doing it: "We went looking for what a long flight costs in the next game" (plain and curious), and the Duran case's closer telling fans to skip the batting average in spring and watch how often he swings through fastballs.

### What the beat writers do

Learned from four Athletic pieces on the Padres, read 2026-12-10 through Rob's subscription: Keith Law's Duran trade analysis, Dennis Lin's piece on the new owners' $400M week, Lin's end-of-season press conference takeaways, and Lin and Katie Woo's Mason Miller extension story. These are patterns, never phrasing. No article text is stored here.

- **The verdict comes first, the number second, as proof.** Law's headline tells you the Padres bought low on Duran. Only then does he give the percentile drop that shows it. The number backs up a sentence the reader already understands.
- **A scene before the stakes.** Lin opens his owners piece on Preller pacing with a phone to his ear, then a four-word paragraph: "Then, he was gone." (Dennis Lin.) Only after the scene come the dollars.
- **Jargon gets a parenthesis, not a lecture.** Law glosses "1st percentile" in one aside about how many players ranked above him, then moves on. The gloss tells you how to read the number. It doesn't define the stat.
- **Plain verbs for what a player does.** Law lists Duran's problems as things you can see: swinging more, chasing more, missing more, getting under high fastballs. No metric names in that sentence at all.
- **Opinion with a person's fingerprints.** Law writes "to me" and makes jokes with a straight face: "his approach is 6 feet underground at this point" (Keith Law). The wit is in the image, never in adjectives.
- **A worked example for anything mechanical.** The Miller story explains the contract's start bonuses by walking through one season of starts and what it adds. One example beats a paragraph of rules.
- **Doubt said once, in plain words.** "What exactly they mean remains unclear." "Seems rather optimistic." One hedge where the doubt is, no stacked qualifiers anywhere else.
- **History as context, not trivia.** Lin measures the new owners against Seidler and against the last lockout winter. The past explains what is happening now.
- **Endings point forward.** A name to watch, a question still open, a team "dreaming as big as ever." Never a recap.
- **"We" and "you" are rare.** The writers barely appear except as "I" in an opinion. The reader is never addressed. Warmth comes from caring about the people involved.

### Rules for site copy

1. **Headline: the plain verdict, in words.** At most one number, and only if it is the news (51,702 miles). Acronyms stay out of headlines.
2. **Dek or first line: why a fan should care.** Name the person, the belief, or the wound it touches (TASTE.md). Then the number, with its comparison, by the second sentence.
3. **Limits go where the reader needs them.** The coverage window and the method sit in the kicker, the source line or the "what this can't tell you" section. Never in the headline, never as the first sentence. The scope guard still applies to every word.
4. **Talk about baseball, not the pipeline.** Cut "engine", "export", "record", "find", "signal", "desk" from reader-facing copy. The method page can describe the machine. Everywhere else, describe the game.
5. **Gloss by telling the reader what to look at.** "What his contact should have earned" beats a definition. One clause, then a concrete play or player.
6. **Say what something is, not what it isn't.** When a test finds nothing, lead with the belief it tested and what turned out to be true. "The old line about cross-country flights doesn't hold up" over "No version of the test finds a cost."
7. **Mix sentence lengths.** After two short sentences, write a long one that carries a comparison or a reason. A one-line paragraph is allowed when it carries a new fact.
8. **Full sentences.** No colon fragments ("Most miles in MLB: 51,702."), no numbers left without a verb.
9. **San Diego in the room.** Name Seoul, Petco, the Dodgers, Seidler, the wound. A sentence that would read the same about any team needs a reason to stay.
10. **"We" for the site, "you" sparingly.** "We" when the site did something ("we checked"). "You" only for something the reader really has done or heard ("you've heard the line"). Never fish ("You buying it?").
11. **One light note per piece, when the stakes are low.** The wit lives in a picture, a plain image, never in "incredible."
12. **End on what to watch.**

### Do and don't, from our own copy

| Don't (as written) | Do |
|---|---|
| What we can say, and where it stops. | The Padres questions fans keep arguing about, answered with the numbers. |
| Stories built from the numbers, each one checked before it goes up. | One fan, a lot of data, and the questions San Diego keeps asking. Every number gets checked before it goes up. |
| Most miles in MLB: 51,702. | No team logged more miles in 2024 than the Padres, at 51,702. |
| No version of the test finds a cost. | The old line about long flights costing a game doesn't hold up. If the cost is real, it's too small to see. |
| wOBA rates every plate appearance by what it is worth, on an on-base-percentage scale. | wOBA is on-base percentage that gives a double more credit than a walk. |
| Padres hitters chased about as often after June 24 | After June 24 the Padres chased about as often as they had before, and so did the rest of the league. |

Every number on the right is the same number the left side printed. A rewrite never adds or changes one.

### Check

Read the headline and dek aloud to someone who follows the Padres but not FanGraphs. If they ask "so what?" or "what's that?", rewrite. Then run the humanizer, then the page-numbers audit and the digit audit, in that order.
