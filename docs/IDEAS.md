# Product ideas

## Review answers beside the original PDF

Proposed for the [roadmap](ROADMAP.md#inline-pdf-review). Teachers checking a faint exponent or a missing question label need to see the handwriting while editing the transcription. Today they can download the PDF, but Graider does not record where each answer appears.

### First release — jump to the page

- Keep **Compare original** for text, TXT and CSV submissions. For PDFs, offer **View in PDF** alongside the student answer. Keep the download available.
- Ask the existing mapping request for an ordered list of one-based page numbers per answer. Allow an empty list. Validate against the uploaded PDF's page count. Incorrect location metadata should never prevent grading.
- Load the original through the authenticated file endpoint only when requested. Show it beside the editable answer on desktop and above it on phones. Keep the reference answer accessible below and preserve drafts.
- Open the first valid page. Offer links to other relevant pages, manual page navigation, pan and zoom. For older answers or unknown locations, open the document without guessing or rerunning mapping.

### Second release — test automatic highlighting

Ask mapping for optional source regions. Each region identifies a page and a rectangle relative to the displayed page, measured from the top left. For example, a region with x 0.12, y 0.45, width 0.76 and height 0.23 begins 12% from the left and 45% from the top. Multiple regions can cover work split across pages.

Validate page numbers, finite coordinates, positive dimensions and bounds. Account for cropping and rotation. Centre the first reliable region with enough margin to see the question label, cap automatic zoom and draw a translucent highlight. Let teachers hide it and navigate freely. For missing work, competing matches or invalid regions, fall back to the page or document.

### How to decide whether to go further

Use authorized, anonymized examples with teacher-marked locations. Include faint handwriting, rotated scans, repeated labels, blank answers and multi-page calculations. Measure correct page jumps, misleading highlights and time to correct an answer separately from transcription accuracy. Compare mapping cost and latency with and without locations.

If model-estimated boxes often point to the wrong work, test a layout detector that assigns IDs to regions before mapping. Let the model select IDs and use the detector's coordinates. Adopt the extra processing only if it improves review enough to justify the cost.
