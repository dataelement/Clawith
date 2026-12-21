# PDF page selection in read_document

A dense first page can exhaust the text budget before the agent sees later
pages. Both personal and group workspaces accept a one-based PDF
`start_page` (default 1). The primary parser and timeout fallback count up
to 50 pages from that point, keeping the original page numbers. The character
budget defaults to 8,000 and cannot exceed 20,000 per call.

Page selection is independent of the character budget. If a page is cut
mid-text, requesting the next page skips the rest of that page. To read more
of it, request that page again with a larger budget. No within-page cursor
or OCR is provided.
