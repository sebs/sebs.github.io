---
layout: post
title: "Interlude: Value stream optimization"
date: 2026-12-06 09:00:00 +0000
permalink: "/2026/12/06/interlude-value-stream-optimization/"
description: "Queues, WIP, Little's Law and the value stream map. The vocabulary for the next parts of the software factory series, in one place."
tags: [agile-practices, teams-and-leadership, tech-strategy]
series: software-factory
og_type: article
render_with_liquid: false
---
A short interlude in the [software factory](/series/software-factory/) series. The next parts talk about queues and WIP a lot, and I would rather have the vocabulary in one place than explain it again every time.

Value stream optimization is making work move from request to delivered value faster and more predictably. The core insight: most delay comes from work sitting in queues, not from people working slowly. So you manage how work flows, not how busy people are.

On the level of a single team it is also called flow management or Kanban flow optimization. The end-to-end version in software goes by "value stream management" (there are tools and certificates for that, of course).

## Two levels

It works on two levels and they complement each other.

The value stream is the whole path, across every team and every handoff. Mapping it is a periodic exercise and it shows where the system is broken. The biggest delays usually sit between teams, not inside them.

The Kanban board is the day to day mechanism that keeps work flowing within one team.

The common pattern: map the stream, find the bottleneck, then apply Kanban practices right at that point.

## The metrics

- Work in progress (WIP): items started but not finished.
- Throughput: items finished per unit of time.
- Cycle time or lead time: elapsed time from start to done, waiting included.
- Process time: the hands-on work time within that.
- Work item age: how long a currently open item has been in progress.
- Percent complete and accurate: how often a step's output is usable downstream without rework.
- Flow efficiency: process time as a share of lead time. Often cited at 15% or lower in knowledge work.

[Little's Law](https://en.wikipedia.org/wiki/Little%27s_law) ties the first three together:

> average cycle time ≈ average WIP ÷ average throughput

If throughput stays the same, the main way to shorten cycle time is to have less in progress at once. Not working faster. Less stuff.

## Optimizing the stream

1. Pick one value stream. A specific product or request type, "feature idea to production" or "order to delivery".
2. Map the current state. Walk the actual process with the people who do the work, queues and handoffs included. (The process in the wiki does not count.)
3. Measure each step. Process time, lead time and percent complete and accurate.
4. Find the waste. Usual suspects are waiting for approvals, handoffs, rework, oversized batches and partially done work.
5. Design a future state. Decide which steps to cut, merge, automate or run in parallel, then implement in small increments and measure again.

The [map](https://en.wikipedia.org/wiki/Value-stream_mapping) usually shows weeks of elapsed time for days of actual work. A few queues (often approvals, testing or release) account for most of the delay.

## Keeping work flowing day to day

- Limit WIP. Cap the items allowed per column or per person. That forces finishing before starting and makes bottlenecks visible.
- Pull, don't push. A stage takes new work only when it has capacity.
- Attack the bottleneck. The slowest stage sets the pace of the whole system, so improving anything else just builds a bigger queue in front of it.
- Watch aging items. An item open longer than most finished items took is the best early warning you get. Walk the board right to left, oldest items first.
- Fix blockers fast. Track why items get blocked, then remove the causes that keep coming back.
- Make items smaller. Smaller, similar-sized items reduce variability.
- Set explicit policies. Clear "done" criteria per column and rules for expedited work, otherwise you get rework and queues nobody sees.

Two charts make flow visible. A cumulative flow diagram shows WIP and bottlenecks over time. A cycle time scatterplot gives percentiles for forecasting, like "85% of items finish within 9 days".

## Common traps

- Optimizing for utilization. Keeping everyone 100% busy maximizes queues.
- Setting WIP limits and then ignoring them.
- Counting a "waiting for review" column as progress, when it is really a queue.
- Improving one team's flow while the real delay sits in a handoff somewhere else in the stream.

p.s. The factory does not have a "waiting for review" column. It does not have review.
