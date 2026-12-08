---
process: a video, from paper to rendered file
owner: Video pipeline supervisor
rules: DESIGN.md
---
1. Take the request: a paper or a fact brief | supervisor | none | in: [user] video request (from the user, or a message from another session) | out: [file] source PDF (the paper or fact brief as one PDF)
2. Prepare the inputs | supervisor | tools/prep.sh | in: [file] source PDF | out: [file] page renders (300 and 80 dpi); [file] extracted text; [file] brief (brief.md with open TODO lines)
3. Fill the brief: audience, format, length | supervisor | tools/brief.sh (refuses an open TODO) | in: [file] brief (brief.md) | out: [message] build prompt (to a fresh build agent)
4. Read the source and state the viewer's intent | build agent | DESIGN.md (Part III, step 1) | in: [message] build prompt; [file] source text (and page renders) | out: [file] viewer's intent (one sentence, at the top of plan.md)
5. Write the narration, then stage it | build agent | vlint plan --check; DESIGN.md (Part III, step 2) | in: [file] viewer's intent; [file] source text | out: [file] staged plan (plan.md with a cite under each fact)
6. Write the scenes and render.sh | build agent or scene writers | tools/writers.py; KIT.md | in: [file] staged plan (plan.md) | out: [file] scene script (the *_vo.py file and render.sh)
7. Check without rendering | build agent | tools/check.sh (vlint static and runtime) | in: [file] scene script | out: [file] check log (0 errors, or findings back to step 6)
8. Draft render | build agent | tools/run_v.sh (one render per video) | in: [file] scene script (checked) | out: [job] draft render; [file] draft video; [file] review sheets
9. Read the review sheets | build agent | tools/review.sh; DESIGN.md (Part III, step 6) | in: [file] review sheets | out: [file] scene fixes (back to step 6)
10. Final render at 1080p | build agent | tools/run_v.sh; vlint quality-cap, output-resolution | in: [file] scene script (reviewed) | out: [job] final render; [file] narrated video (and a small copy); [file] watch sheets
11. Read the watch sheets | build agent, then supervisor | tools/watch.sh | in: [file] watch sheets | out: [file] scene fixes (back to step 6); [file] finished video (ready for review)
12. Independent review before the video is shown to other people, once per version: one kind of check per agent, one verifier | fresh agents | workflows/video-review.js | in: [file] finished video; [file] source text | out: [message] confirmed findings (ranked, to the supervisor)
13. Fix each confirmed finding and render again | build agent | steps 7 to 11 | in: [message] confirmed findings | out: [file] corrected video
14. Fold each lesson into a rule or a check | build agent, supervisor | DESIGN.md (section 0); vlint selftest (tools/hooks/pre-commit) | in: [message] confirmed findings (mistakes found in the build and the review); [user] viewer notes (tools/feedback.py) | out: [commit] rule change (a sharper DESIGN.md rule or a new lint rule, for every later video)
15. Commit, publish, send | supervisor | tools/publish.py | in: [file] corrected video | out: [commit] video sources; [post] published video (on the viewers' site; viewers' notes come back to step 14); [user] video file (sent to the user when the video is private)
