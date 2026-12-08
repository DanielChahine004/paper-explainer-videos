---
process: a video, from paper to rendered file
owner: Video pipeline supervisor
rules: DESIGN.md
---
1. Take the request: a paper or a fact brief | supervisor | none | in: a request from the user or another session | out: the source as one PDF
2. Prepare the inputs | supervisor | tools/prep.sh | in: the source PDF | out: page renders, extracted text, brief.md with open TODO lines
3. Fill the brief: audience, format, length | supervisor | tools/brief.sh (refuses an open TODO) | in: brief.md | out: the build prompt, to a fresh build agent
4. Read the source and state the viewer's intent | build agent | DESIGN.md (Part III, step 1) | in: build prompt, source text and pages | out: one sentence of intent
5. Write the narration, then stage it | build agent | vlint plan --check; DESIGN.md (Part III, step 2) | in: intent, source | out: plan.md with a cite under each fact
6. Write the scenes and render.sh | build agent or scene writers | tools/writers.py; KIT.md | in: plan.md | out: the scene script
7. Check without rendering | build agent | tools/check.sh (vlint static and runtime) | in: scene script | out: 0 errors, or findings back to step 6
8. Draft render | build agent | tools/run_v.sh (one render per video) | in: checked scene script | out: draft video and review sheets
9. Read the review sheets | build agent | tools/review.sh; DESIGN.md (Part III, step 6) | in: review sheets | out: fixes back to step 6
10. Final render at 1080p | build agent | tools/run_v.sh; vlint quality-cap, output-resolution | in: reviewed scenes | out: narrated video, small copy, watch sheets
11. Read the watch sheets | build agent, then supervisor | tools/watch.sh | in: watch sheets | out: fixes back to step 6, or a video ready for review
12. Independent review before the video is shown to other people, once per version: one kind of check per agent, one verifier | fresh agents | workflows/video-review.js | in: finished video, its source | out: confirmed findings, ranked, to the supervisor
13. Fix each confirmed finding and render again | build agent | steps 7 to 11 | in: confirmed findings | out: corrected video
14. Fold each lesson into a rule or a check | build agent, supervisor | DESIGN.md (section 0); vlint selftest (tools/hooks/pre-commit) | in: mistakes and viewer feedback (tools/feedback.py) | out: a sharper rule or a new lint rule, to every later video
15. Commit, publish, send | supervisor | tools/publish.py | in: corrected video | out: the video on the viewers' site or sent to the user; viewers' notes come back to step 14
