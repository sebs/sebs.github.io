---
layout: post
title: "This factory has a review column"
date: 2026-12-07 09:00:00 +0000
permalink: "/2026/12/07/this-factory-has-a-review-column/"
description: "Value stream lessons from a project that does review: look at the waits inside the work, cap the review loop, make tests cheap, and keep the owner off the critical path."
tags: [agile-practices, teams-and-leadership, tech-strategy]
series: software-factory
og_type: article
render_with_liquid: false
---
The interlude ended with the factory not having a "waiting for review" column. The thirty CLIs of the software factory still don't. The other project I run with Claude Code does: Zhúlóng Quest, a browser strategy game on the Warzone 2100 engine, where you program the AI and the battles fight themselves. Every story there has a Definition of Ready, a Definition of Done and a `/code-review`, and most of the process lives in skills. Each one exists because something went wrong once.

So same vocabulary, but a stream with a review column in it. What I took from a week of it is less about the game and more about running any stream where an agent writes the code.

## Look at the waits inside the work

You don't need a tool for flow numbers. A pre-commit hook writes the backlog into every commit, so git has the state of the board at every point and a small script reads it back. Cheap, and it can't drift from reality.

The first number that comes out looks bad: flow efficiency in the low single digits, from story written to done. Before panicking about that, look at how the backlog gets filled. Stories here get written in batches, a few dozen in one evening, and then pulled one at a time. A big batch in front of a WIP of one gives you low flow efficiency by construction. Little's Law is not very exciting at WIP one: the story ranked low is supposed to wait.

The waits worth looking at are the ones inside the work, between "started" and "done". That's where the constraint was, and it moved twice.

## Cap the review loop

Theory of Constraints: find the step where everything piles up. Early on that was review, and nobody had to look hard. One story had about an hour of actual work and then twenty-something review rounds.

An agent reviewing agent code always finds something new. "Review until nothing new" does not converge, it just gets more expensive. The real bugs show up in the first rounds. After that it's nits and already rejected findings coming back, plus the regressions from fixing nits one round at a time. A waste of tokens, I called it back then.

The rule now: stop when a round has no important finding, and stop after three rounds anyway. Leftover nits go on the ticket, not into round four. The typical story went from seven rounds to one. Honest footnote, the stories after the cap were also smaller, so the cap doesn't get all of the credit.

The second lesson took longer: fixes introduce bugs. One fix for a review finding broke every push notification, another one could deadlock and had to be reverted. So the boring rule is to run the affected tests after every change and before every review round. No review of untested code. Which works fine, as long as the tests are cheap.

## Make the tests cheap

They were not. Every test file started its own database container and built the world from scratch, migrations included. On a busy host a full run took up to half an hour. My comment at the time:

> Development will be a very slow process if 1200 tests take that long.

The fix was one container for the whole run, a template database that each test copies instead of building, and a few files in parallel. Two minutes for everything. It was one of the cheapest stories of the week and by far the most profitable, and it sat unwritten until the waiting got unbearable. That's the pattern I would watch for anywhere: the story that removes a wait never looks urgent, because the wait is spread thin over every other story.

The machine is the other half. Image builds, engine tests, battle runs and test containers all share one development host, and under load the battles ran something like fifty times slower. Treat the box like any other station in the stream. Check the load first, run one heavy job at a time and the cheapest check first, and use the wait to write evidence instead of starting a second heavy job. Also never write down a number measured on a busy host as *the* number.

## The last constraint is me

Classic waiting on the owner, and smaller than I expected. Gaps and contradictions in my own design docs go into a feedback file. Claude writes down what it assumed and moves on, and only a few of them actually waited for me. Keeping the owner off the critical path on purpose works. Commits and merges still wait for my go, but that takes seconds now.

What doesn't get faster by typing: a playtest needs a handful of people for an afternoon, and that story has been in the backlog for days. And attention. A review round is long and the agent is silent while it runs, so the skills now say things like "tell the user between rounds; silence is not progress". How long the agent waited for me, I can't say. Nobody wrote it down.

Which is the general problem. The tickets record no waiting at all. The skills ask for `Flow: waited 14 minutes for <what>` lines and none were ever written, the waits only exist in the prose. Review rounds have counts but no durations. First-pass yield, the share of stories that get through the first review without an important finding, isn't counted. If you want to see your stream, record the waits, not just the work.

And the cap has become the normal case, most stories now use all three rounds while the first round still finds real bugs. So the next step is not another review rule. It's moving the check to where the error happens: a test, a type, a helper that takes the locks in the right order.

As a picture it's the old TDD loop, red, green, refactor, still working as it always did. What's new is that green code can go to the agent, and its review can warrant a refactor or turn a finding into a new failing test. Around that there are two more loops. Each outer loop is slower and more expensive than the one inside, and whatever it catches should come back as a failing test in the inner one, so it gets caught there next time.

<figure>
<svg viewBox="0 0 720 300" width="100%" role="img" aria-labelledby="tdd-loop-title tdd-loop-desc" font-family="inherit" font-size="13" fill="currentColor">
<title id="tdd-loop-title">Extended TDD loop with agent review inside it and feedback from CI and deploy</title>
<desc id="tdd-loop-desc">The inner loop is the classic red, green, refactor. Green code can also go to agent review, which can warrant a refactor, and a review finding becomes a new failing test. The loop hands over to CI, then deploy. Both feed back into the inner loop: a red build and an incident each become a new failing test.</desc>
<defs><marker id="tdd-arrow" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse"><path d="M0,0 L10,5 L0,10 z" fill="currentColor"/></marker></defs>
<rect x="10" y="10" width="440" height="220" rx="8" fill="none" stroke="currentColor" stroke-dasharray="5 4" opacity="0.6"/>
<text x="230" y="218" text-anchor="middle" opacity="0.8">TDD loop · minutes</text>
<rect x="30" y="55" width="100" height="40" rx="6" fill="none" stroke="var(--cds-support-error, #da1e28)" stroke-width="2"/>
<text x="80" y="80" text-anchor="middle">Red: test</text>
<rect x="170" y="55" width="100" height="40" rx="6" fill="none" stroke="var(--cds-support-success, #24a148)" stroke-width="2"/>
<text x="220" y="80" text-anchor="middle">Green: code</text>
<rect x="100" y="150" width="100" height="40" rx="6" fill="none" stroke="currentColor" stroke-width="1.5"/>
<text x="150" y="175" text-anchor="middle">Refactor</text>
<rect x="310" y="50" width="120" height="50" rx="6" fill="none" stroke="currentColor" stroke-width="1.5"/>
<text x="370" y="71" text-anchor="middle">Agent review</text>
<text x="370" y="89" text-anchor="middle" opacity="0.7">max 3 rounds</text>
<rect x="480" y="145" width="110" height="50" rx="6" fill="none" stroke="currentColor" stroke-width="1.5"/>
<text x="535" y="166" text-anchor="middle">CI</text>
<text x="535" y="184" text-anchor="middle" opacity="0.7">minutes</text>
<rect x="620" y="145" width="90" height="50" rx="6" fill="none" stroke="currentColor" stroke-width="1.5"/>
<text x="665" y="166" text-anchor="middle">Deploy</text>
<text x="665" y="184" text-anchor="middle" opacity="0.7">hours, days</text>
<g fill="none" stroke="currentColor" stroke-width="1.5" marker-end="url(#tdd-arrow)">
<path d="M130,75 H168"/>
<path d="M122,148 L85,97"/>
<path d="M215,96 L178,148"/>
<path d="M270,75 H308"/>
<path d="M330,101 L203,159"/>
<path d="M450,170 H478"/>
<path d="M590,170 H618"/>
</g>
<g fill="none" stroke="currentColor" stroke-width="1.5" stroke-dasharray="4 3" marker-end="url(#tdd-arrow)">
<path d="M370,50 V32 H80 V53"/>
<path d="M535,195 V260 H230 V232"/>
<path d="M665,195 V285 H120 V232"/>
</g>
<text x="225" y="26" text-anchor="middle">finding becomes a test</text>
<text x="345" y="142" text-anchor="middle" opacity="0.8">warrants a refactor</text>
<text x="450" y="254" text-anchor="middle">red build becomes a test</text>
<text x="560" y="279" text-anchor="middle">incident becomes a test</text>
</svg>
<figcaption>Red, green, refactor stays. The agent reviews green code and can warrant a refactor. CI and deploy feed back as new failing tests.</figcaption>
</figure>

p.s. The factory from the series still has no "waiting for review" column. This one has one. It's called round two.
