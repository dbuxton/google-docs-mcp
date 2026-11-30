#!/usr/bin/env python3
"""
google-docs-mcp — Surgical Google Docs editing for AI agents
=============================================================
Exposes Google Docs and Drive operations as MCP tools.

Core abstraction: search-by-text, not by character index.
LLMs describe WHAT they want to change; the server figures out WHERE.
All edits use real batchUpdate — version history is preserved.
Text edits can instead record their change as a suggestion
(suggest=True). Raw API tools cover additional structural operations.

Tools:
  Editing:  docs_get, docs_search_replace, docs_insert_after,
            docs_insert_before, docs_set_paragraph_text, docs_delete_paragraph, docs_append,
            docs_batch_replace
  Advanced: docs_get_raw, docs_advanced_edit
  Suggestions: docs_list_suggestions, docs_review_suggestions
  Format:   docs_format_paragraphs, docs_format_text
  Comments: docs_add_comment, docs_read_comments, docs_reply_to_comment,
            docs_resolve_comment, docs_delete_comment
  Manage:   docs_list, docs_find_folders, docs_create, docs_copy

Auth (in priority order):
  1. GOOGLE_DOCS_MCP_TOKEN env var   — standalone token (auth_setup.py)
  2. GOOGLE_DRIVE_MCP_TOKEN env var  — backward-compatible alias
  3. GOOGLE_DOCS_TOKEN_FILE env var  — legacy gog alias
  4. ~/.google-docs-mcp/token.json   — default standalone location
  5. ~/.google-drive-mcp/token.json  — backward-compatible fallback
  6. GOG_KEYRING_PASSWORD env var    — auto-export from gog CLI

Setup:
  python3 auth_setup.py --credentials ~/credentials.json
  python3 auth_setup.py --credentials ~/credentials.json --headless  # no browser
  GOOGLE_DOCS_MCP_CLIENT_ID=... GOOGLE_DOCS_MCP_CLIENT_SECRET=... python3 auth_setup.py

Transport: stdio (Claude Desktop / OpenClaw MCP config)
"""

from __future__ import annotations

import json
import logging
import os
import sys
from typing import Literal, Optional

# Add the docs-edit script to path (if running from the repo alongside that skill)
# Or copy docs_edit.py here — we bundle a copy for standalone use.
sys.path.insert(0, os.path.dirname(__file__))

from fastmcp import FastMCP
import docs_edit

logging.basicConfig(level=logging.WARNING, stream=sys.stderr)

mcp = FastMCP(
    name="google-docs-mcp",
    instructions="""
Surgical Google Docs editing — search by text for common edits.
Text inside tables is read, matched and edited like any other text. Use the general
docs_advanced_edit tool for headers/footers, images, sections, tabs, tables and other
document elements, with docs_get_raw to inspect their native structure first.

TOOLS, with their exact parameter names (name=value is the default):
  Reading
    docs_get(doc_id)                     Document structure: paragraphs + plain text
    docs_get_raw(doc_id, fields="")      Native Docs JSON: all tabs, elements, IDs, revisionId
    docs_list(query="", limit=20, folder="", modified_after="", modified_before="", recursive=False, include_office_files=False, include_text_files=False)
                                         Docs newest first; filter by text, folder (ID/link/name), date
    docs_find_folders(name, limit=20)    Folders by name, with their parent: get a folder ID
  Editing — each takes suggest=True to propose the change instead of making it
    docs_search_replace(doc_id, find, replace, occurrence=1, regex=False, suggest=False)
    docs_insert_after(doc_id, anchor, text, rich=True, suggest=False)
    docs_insert_before(doc_id, anchor, text, rich=True, suggest=False)
    docs_set_paragraph_text(doc_id, paragraph, text, expect_text=None, rich=False, suggest=False)   by docs_get index; fills EMPTY paragraphs/cells
    docs_delete_paragraph(doc_id, anchor, suggest=False)
    docs_append(doc_id, text, rich=True, suggest=False)
    docs_batch_replace(doc_id, replacements_json, suggest=False)   atomic, one API call
  Advanced editing — headers/footers, images, sections, tabs, tables and other structures
    docs_advanced_edit(doc_id, requests_json, required_revision_id, suggest=False, dry_run=False)
  Suggestions — tracked changes that a person accepts or rejects in Docs
    docs_list_suggestions(doc_id, include_closed=False)
    docs_review_suggestions(doc_id, action, suggestion_ids)   action: accept | reject | delete
  Comments
    docs_add_comment(doc_id, comment, anchor_text, occurrence=1, assignee_email="")
    docs_read_comments(doc_id, include_resolved=False)
    docs_reply_to_comment(doc_id, comment_id, reply)
    docs_resolve_comment(doc_id, comment_id, reply="")
    docs_delete_comment(doc_id, comment_id)
  Formatting — fix structure that has gone wrong; JSON list of operations, atomic, dry_run to preview
    docs_format_paragraphs(doc_id, operations_json, dry_run=False)   lists, heading styles, alignment, spacing
    docs_format_text(doc_id, operations_json, dry_run=False)         bold/italic/underline, font, colour, links
  Documents
    docs_create(title, initial_text="")
    docs_copy(doc_id, name="", folder_id="")   Duplicate a doc (or any Drive file): fill in a template
    docs_convert_to_google_doc(file_id, name="")   Google Doc copy of a Word/RTF/text/HTML/PDF file

SUGGESTIONS vs EDITS:
  Use suggest=True when the user asks you to propose, suggest, redline or "track"
  changes, or says not to edit the document directly. The text is left alone and
  Docs shows the change for the owner to accept or reject. Otherwise edits are
  applied directly.
  After suggest=True, docs_get shows the text as it will read once every suggestion
  is accepted, so later anchors should quote that text. docs_list_suggestions shows
  what each suggestion changes; docs_review_suggestions accepts/rejects/deletes them.
  Suggestions appear as made by the signed-in Google account.

FIXING FORMATTING (lists, headings, alignment, bold/links) — for structure that has gone wrong:
  docs_get shows each paragraph's list (id, level, bullet/numbered), alignment, indent_start and
  inline formats. Then repair it with docs_format_paragraphs / docs_format_text, which take a JSON
  list of operations, apply them atomically, select by anchor text or regex, and support
  dry_run=True to preview. They edit directly (they cannot be suggestions).

ADVANCED EDITS:
  docs_get_raw returns the original API structure, including
  tables, headers, footers, footnotes, images, sections, named ranges and child tabs.
  Then docs_advanced_edit sends native Request objects unchanged to Google. Read
  indices/IDs from that snapshot and pass its revisionId as required_revision_id.
  Copy tabId/segmentId into each request's appropriate location/range; indices are
  UTF-16 offsets local to that tab/segment. Requests run in order; earlier edits can
  shift later indices. Re-read after a structural edit or revision conflict.
  The tool description includes recipes for headers/footers, images, sections, tabs
  and tables. Creation replies supply new IDs; read again before editing new elements.
  Use explicit field masks for style/property updates. Dry_run checks only the
  request envelope and previews the body; Google validates
  payloads at execution. suggest=True uses the same confirmation checks as text edits,
  but Google rejects some request types in suggest mode. Never retry as a direct edit
  when the user asked for suggestions. Use the dedicated comment tools for comments.
  Request schemas: https://developers.google.com/workspace/docs/api/reference/rest/v1/documents/request

FILLING IN A TEMPLATE: docs_copy the template, then edit the copy by its returned id (never the
original). Edits apply to the copy only, so one template can serve any number of documents.

WORKING THROUGH A FOLDER ("every doc in folder X changed since Sunday"):
  Call docs_list with folder="X", modified_after="2026-11-29", limit=1000; add recursive=True for
  subfolders, include_office_files=True for Word files/PDFs and include_text_files=True for
  .md/.markdown/.txt files. folder takes an ID, a Drive
  link or an exact name; if a name is ambiguous the error lists the candidates, or use
  docs_find_folders first. Check "truncated" so no doc is missed, then process each id.
  A bare date means 00:00 UTC; give a time with an offset to be exact in another time zone.

TYPICAL WORKFLOW:
  1. docs_get — read the document
  2. docs_search_replace / docs_insert_after / etc. — make targeted edits
  3. docs_get — verify changes
  For redlining: the same edits with suggest=True → docs_list_suggestions
  To fix messy formatting: docs_get → docs_format_paragraphs / docs_format_text
  (dry_run first for large changes) → docs_get.
  For review: docs_add_comment → docs_read_comments → docs_resolve_comment

WORD FILES AND PDFS (not Google Docs): only real Google Docs can be edited or given suggestions.
docs_get still reads a .docx (text, tables, and Word's tracked changes shown as suggestions,
which docs_list_suggestions lists read-only) and a PDF (text). The comment tools fall back to
Drive comments on the whole file ("source": "drive"); comments saved inside a .docx are
listed with "origin": "embedded" and are read-only. To edit a .docx or accept its tracked
changes, make a Google Doc copy first with docs_convert_to_google_doc: it keeps tables and turns
tracked changes into suggestions and Word comments into ordinary comments.
docs_list lists Word files and PDFs only with include_office_files=True.
Markdown (.md, .markdown) and plain-text (.txt) files: docs_get reads their text exactly as
stored (read-only); docs_list lists them only with include_text_files=True.

All edits preserve version history. Use short, distinctive anchor text
(a few unique words) for reliable text matching.
""".strip(),
)


@mcp.tool
def docs_get(doc_id: str) -> str:
    """
    Read a Google Doc and return its structure as JSON.

    Returns title, list of paragraphs (with text, style, start/end indices),
    and the full plain text. Use this before editing to understand the document.

    Paragraphs inside tables are included in document order, each with a
    "table_cell" giving its table, row and column.

    If the document has pending suggestions, the text is the document as it will
    read once they are all accepted (suggested deletions are hidden). Paragraphs a
    suggestion touches carry "suggestions" (IDs), and "suggestion_ids" lists them
    all; docs_list_suggestions shows what each one changes.

    A .docx stored in Drive reads the same way (but cannot be edited). A PDF is
    readable too: its extracted text comes back in plain_text with a "warning"
    that it is a read-only PDF, not a Google Doc. A Markdown (.md, .markdown) or
    plain-text (.txt) file comes back the same way, its text exactly as stored.

    Args:
        doc_id: Google Doc ID (from the URL: /document/d/{DOC_ID}/edit) or a
                Drive file ID of a PDF
    """
    result = docs_edit.get(doc_id)
    return json.dumps(result, indent=2)


@mcp.tool
def docs_get_raw(doc_id: str, fields: str = "") -> str:
    """
    Read native Google Docs API JSON for structural edits, including all tabs.

    Exposes tables/cells, headers, footers, footnotes, images, sections, named
    ranges, styles and nested tabs with their original indices and IDs. Uses
    SUGGESTIONS_INLINE so indices remain valid for docs_advanced_edit. Unlike
    docs_get, suggested deletions remain in the returned text runs.

    Find the target using tabProperties.tabId/title (traverse childTabs too).
    Within documentTab: body.content contains paragraphs, tables and sectionBreaks;
    headers/footers/footnotes are maps keyed by segment ID; inlineObjects and
    positionedObjects are maps keyed by object ID. DocumentStyle and sectionStyle
    identify the headers/footers used by each section. Table rows/cells each have
    their own content and indices. An omitted startIndex is zero in the API JSON.
    Use fields="tabs" for all tab content; nested field masks can narrow a large read.

    Args:
        doc_id: Google Doc ID
        fields: Optional Google partial-response field mask, e.g. "tabs".
                documentId and revisionId are always requested alongside it.

    Returns:
        The unmodified API response. Content is under tabs[].documentTab and
        recursively under childTabs. Pass revisionId to docs_advanced_edit.
    """
    return json.dumps(docs_edit.get_raw(doc_id, fields), indent=2)


@mcp.tool
def docs_advanced_edit(
    doc_id: str, requests_json: str, required_revision_id: str,
    suggest: bool = False, dry_run: bool = False,
) -> str:
    """
    Make advanced edits to headers, footers, images, sections, tabs, tables and more.

    Covers inserting/deleting tables, rows and columns, merging cells, table
    styles, headers/footers, images, sections, page breaks, tabs and any other
    supported documents.batchUpdate Request. Prefer the anchor tools for common
    text edits. This is the general structural editing tool; individual element
    types do not need separate tools.

    Read docs_get_raw first. Use returned UTF-16 indices and IDs; include tabId
    and segmentId where required by each request. Requests execute in order, so
    earlier edits may shift later indices. Google rejects the batch if its
    revision has changed; re-read and rebuild instead of retrying stale indices.

    Workflow: docs_get_raw -> identify the actual element -> optionally dry_run
    -> docs_advanced_edit -> docs_get_raw to verify. Requests below are independent
    examples, NOT one batch. Replace TAB_ID, SEGMENT_ID, IMAGE_ID, URLs and numeric
    indices with values from the current document; never count characters by eye.

    HEADERS / FOOTERS / FOOTNOTES
      Inspect documentTab.headers/footers/footnotes and documentStyle/sectionStyle
      header/footer IDs to find the segment actually used by the target section.
      Check which sections share that ID before changing inherited header/footer text.
      Edit existing segment text with insertText/deleteContentRange/updateTextStyle,
      setting segmentId AND tabId on the location/range. Preserve its final newline.
      Append to an existing segment:
        {"insertText":{"endOfSegmentLocation":{"segmentId":"SEGMENT_ID","tabId":"TAB_ID"},"text":"Confidential"}}
      Create a missing header (createFooter has the same shape):
        {"createHeader":{"type":"DEFAULT","sectionBreakLocation":{"index":0,"tabId":"TAB_ID"}}}
      Use the target section break's index. The first break (index 0) sets the tab's
      document default; later breaks set a section header. Existing headers cause
      an error, so inspect before creating. The reply returns headerId/footerId;
      read again, then insert content in a second call using that ID as segmentId.
      To remove a header use deleteHeader:{headerId,tabId}; for a footer use
      deleteFooter:{footerId,tabId}. Deleting a section override may restore inheritance.
      createFootnote takes a body location and returns footnoteId for a later edit.

    IMAGES
      Map paragraph inlineObjectElement.inlineObjectId to documentTab.inlineObjects;
      floating objects are in positionedObjects. Read the image object ID to replace:
        {"replaceImage":{"imageObjectId":"IMAGE_ID","uri":"https://example.com/image.png","imageReplaceMethod":"CENTER_CROP","tabId":"TAB_ID"}}
      Insert at a paragraph location (optionally add segmentId for a header/footer):
        {"insertInlineImage":{"uri":"https://example.com/image.png","location":{"index":1,"tabId":"TAB_ID"},"objectSize":{"width":{"magnitude":120,"unit":"PT"}}}}
      Google must be able to fetch the image URL; local paths and private URLs do not
      work. Inline images are deleted with deleteContentRange over their exact element
      range; floating images use deletePositionedObject:{objectId,tabId}. Replacement
      keeps the existing bounds and CENTER_CROP can crop; some image effects are lost.

    SECTIONS / PAGE LAYOUT
      Read body.content[].sectionBreak.sectionStyle and documentTab.documentStyle.
      Change only named fields; fields is relative to the style, not prefixed by it:
        {"updateSectionStyle":{"range":{"startIndex":1,"endIndex":2,"tabId":"TAB_ID"},"sectionStyle":{"marginLeft":{"magnitude":54,"unit":"PT"}},"fields":"marginLeft"}}
        {"updateDocumentStyle":{"documentStyle":{"marginTop":{"magnitude":54,"unit":"PT"}},"fields":"marginTop","tabId":"TAB_ID"}}
      A section range affects every section it overlaps. Body-only breaks omit segmentId:
        {"insertSectionBreak":{"sectionType":"NEXT_PAGE","location":{"index":1,"tabId":"TAB_ID"}}}
      insertPageBreak uses a body paragraph location too. Some page-layout features
      require paged mode; inspect documentStyle and respect Google's restrictions.

    TABS
      Inspect tabs[].tabProperties and recurse through childTabs. Create/rename:
        {"addDocumentTab":{"tabProperties":{"title":"Appendix"}}}
        {"updateDocumentTabProperties":{"tabProperties":{"tabId":"TAB_ID","title":"Appendix"},"fields":"title"}}
      Use tabProperties.index/parentTabId to position or nest tabs (explicit fields
      for updates). Read the new tab's ID from the reply or a fresh document read.
      deleteTab:{tabId} also deletes that tab's children. Most requests default to
      the first tab; replaceAllText, deleteNamedRange and replaceNamedRangeContent
      default to all tabs, so scope those with tabsCriteria:{tabIds:[...]}.

    TABLES / ROWS / COLUMNS
      Find the table in body/segment content; use its structural startIndex, not
      a cell paragraph's start. Match text to the intended table/row and inspect
      tableCellStyle.rowSpan/columnSpan before deleting a merged cell's row/column:
        {"deleteTableRow":{"tableCellLocation":{"tableStartLocation":{"index":10,"tabId":"TAB_ID"},"rowIndex":1,"columnIndex":0}}}
      Row/column indices start at zero. deleteTableColumn uses the same location;
      insertTableRow adds insertBelow, insertTableColumn adds insertRight. A merged
      cell can delete multiple rows/columns; deleting the last removes the table.
      mergeTableCells/unmergeTableCells take tableRange with tableCellLocation and
      rowSpan/columnSpan. Use updateTableCellStyle/updateTableRowStyle/
      updateTableColumnProperties for formatting. Insert tables in one call, read
      the resulting cell indices, then populate text in a later call.

    Use narrow field masks to avoid resetting unrelated styles. Do not delete final
    segment/cell newlines or only part of a structural element. The API may expose
    read-only fields without a mutation request; do not invent unsupported methods.
    Schemas: https://developers.google.com/workspace/docs/api/reference/rest/v1/documents/request

    Args:
        doc_id: Google Doc ID
        requests_json: Non-empty JSON array of native Request objects. Each
                       object has exactly one request type mapped to its payload.
        required_revision_id: revisionId from the document snapshot used to plan edits
        suggest: Record suggestions; Google refuses some request types in this mode.
                 Never fall back to direct edits if suggestions were requested.
        dry_run: Preview the body without writing. Checks the envelope locally;
                 does NOT validate payloads or revision against Google.

    Returns:
        ok, dry_run, request_count, and the full Google response (replies,
        writeControl, etc.), or body for a preview. Suggestion IDs are verified
        when suggest=True, just as for the anchor-based editing tools.
    """
    result = docs_edit.advanced_edit(
        doc_id, json.loads(requests_json), required_revision_id, suggest=suggest, dry_run=dry_run,
    )
    return json.dumps(result, indent=2)


@mcp.tool
def docs_search_replace(
    doc_id: str,
    find: str,
    replace: str,
    occurrence: int = 1,
    regex: bool = False,
    suggest: bool = False,
) -> str:
    """
    Find text in a Google Doc and replace a specific occurrence.

    Preserves document history — uses real batchUpdate, not delete-and-rewrite.
    Text inside tables is found too.

    Args:
        doc_id:     Google Doc ID
        find:       Text to search for (or regex pattern if regex=True)
        replace:    Text to replace it with
        occurrence: Which occurrence to replace. 1 = first (default), 2 = second,
                    0 = replace ALL occurrences.
        regex:      If True, treat `find` as a Python regular expression
        suggest:    If True, record the change as a suggestion for the owner to
                    accept or reject instead of editing the text

    Returns:
        JSON with: ok, replaced (original text), at_index, occurrences_found
        (and, when suggest=True, suggested and suggestion_ids, the suggestions created)
    """
    result = docs_edit.search_replace(doc_id, find, replace, occurrence, regex, suggest=suggest)
    return json.dumps(result, indent=2)


@mcp.tool
def docs_insert_after(
    doc_id: str, anchor: str, text: str, rich: bool = True, suggest: bool = False
) -> str:
    """
    Insert a new paragraph immediately after the paragraph containing `anchor`.

    The anchor is matched case-insensitively as a substring of the paragraph.

    Rich formatting is ON by default. Set rich=False to insert literal text.

    Supported rich subset:
      - # / ## / ### headings
      - - item / * item bullet lists
      - 1. item / 1) item numbered lists
      - **bold**, *italic*, ***bold italic***

    Args:
        doc_id:  Google Doc ID
        anchor:  Text to search for to find the target paragraph
        text:    Text to insert as the new paragraph
        rich:    If True (default), interpret simple markdown-like formatting natively
        suggest: If True, record the insertion as a suggestion instead of editing the text

    Returns:
        JSON with: ok, inserted_after (matched paragraph preview), at_index
        (and, when suggest=True, suggested and suggestion_ids, the suggestions created)
    """
    result = docs_edit.insert_after(doc_id, anchor, text, rich=rich, suggest=suggest)
    return json.dumps(result, indent=2)


@mcp.tool
def docs_insert_before(
    doc_id: str, anchor: str, text: str, rich: bool = True, suggest: bool = False
) -> str:
    """
    Insert a new paragraph immediately before the paragraph containing `anchor`.

    The anchor is matched case-insensitively as a substring of the paragraph.

    Rich formatting is ON by default. Set rich=False to insert literal text.

    Supported rich subset:
      - # / ## / ### headings
      - - item / * item bullet lists
      - 1. item / 1) item numbered lists
      - **bold**, *italic*, ***bold italic***

    Args:
        doc_id:  Google Doc ID
        anchor:  Text to search for to find the target paragraph
        text:    Text to insert as the new paragraph
        rich:    If True (default), interpret simple markdown-like formatting natively
        suggest: If True, record the insertion as a suggestion instead of editing the text

    Returns:
        JSON with: ok, inserted_before (matched paragraph preview), at_index
        (and, when suggest=True, suggested and suggestion_ids, the suggestions created)
    """
    result = docs_edit.insert_before(doc_id, anchor, text, rich=rich, suggest=suggest)
    return json.dumps(result, indent=2)


@mcp.tool
def docs_set_paragraph_text(
    doc_id: str, paragraph: int, text: str, expect_text: str | None = None,
    rich: bool = False, suggest: bool = False,
) -> str:
    """
    Set the text of one paragraph by position, including an EMPTY paragraph.

    The anchor tools need existing text to match, so they cannot write into a blank
    line or an empty table cell. Address the paragraph by the "index" docs_get gives it
    (0-based; table cells appear there too, with "table_cell"). Existing text is replaced.
    Indices shift when paragraphs are added or removed: re-read with docs_get after
    structural edits, or pass expect_text to fail safely if the paragraph has changed.

    Args:
        doc_id:      Google Doc ID
        paragraph:   The "index" of the paragraph in docs_get's paragraphs list
        text:        Text to put in the paragraph
        expect_text: Optional current text the paragraph must have (use "" for an empty one)
        rich:        If True, interpret simple markdown-like formatting (default False: literal)
        suggest:     If True, record the change as a suggestion instead of editing the text

    Returns:
        JSON with: ok, paragraph, replaced (previous text), at_index
        (and, when suggest=True, suggested and suggestion_ids, the suggestions created)
    """
    result = docs_edit.set_paragraph_text(
        doc_id, paragraph, text, expect_text=expect_text, rich=rich, suggest=suggest
    )
    return json.dumps(result, indent=2)


@mcp.tool
def docs_delete_paragraph(doc_id: str, anchor: str, suggest: bool = False) -> str:
    """
    Delete the paragraph(s) containing `anchor` text.

    Deletes ALL paragraphs that contain the anchor string (case-insensitive).
    If the anchor matches only one paragraph, only that paragraph is deleted.
    Paragraphs inside tables count. Docs won't delete the closing newline of the last
    paragraph of the document or of a table cell, or of one directly before a table
    or section break, so those are emptied rather than removed.

    Args:
        doc_id:  Google Doc ID
        anchor:  Text to search for in paragraphs to delete
        suggest: If True, record the deletion as a suggestion instead of editing the text

    Returns:
        JSON with: ok, deleted_count, deleted (list of deleted paragraph previews)
        (and, when suggest=True, suggested and suggestion_ids, the suggestions created)
    """
    result = docs_edit.delete_paragraph(doc_id, anchor, suggest=suggest)
    return json.dumps(result, indent=2)


@mcp.tool
def docs_append(doc_id: str, text: str, rich: bool = True, suggest: bool = False) -> str:
    """
    Append a new paragraph at the end of a Google Doc.

    Rich formatting is ON by default. Set rich=False to append literal text.

    Supported rich subset:
      - # / ## / ### headings
      - - item / * item bullet lists
      - 1. item / 1) item numbered lists
      - **bold**, *italic*, ***bold italic***

    Args:
        doc_id:  Google Doc ID
        text:    Text to append as the final paragraph
        rich:    If True (default), interpret simple markdown-like formatting natively
        suggest: If True, record the addition as a suggestion instead of editing the text

    Returns:
        JSON with: ok, appended (text preview), at_index
        (and, when suggest=True, suggested and suggestion_ids, the suggestions created)
    """
    result = docs_edit.append(doc_id, text, rich=rich, suggest=suggest)
    return json.dumps(result, indent=2)


@mcp.tool
def docs_batch_replace(doc_id: str, replacements_json: str, suggest: bool = False) -> str:
    """
    Apply multiple find→replace operations atomically in a single batchUpdate.

    All replacements are applied in one API call (end-of-document first to
    preserve index validity). Either ALL changes succeed, or none do.

    Args:
        doc_id:           Google Doc ID
        replacements_json: JSON array of replacements, e.g.:
                          '[{"find": "Q1", "replace": "Q2"},
                            {"find": "draft", "replace": "final", "occurrence": 0}]'

                          Each item: {"find": str, "replace": str,
                                      "occurrence": int (default 1, 0=all),
                                      "regex": bool (default false)}
        suggest:          If True, record the changes as suggestions instead of
                          editing the text

    Returns:
        JSON with: ok, applied (count), changes (list of what changed)
        (and, when suggest=True, suggested and suggestion_ids, the suggestions created)
    """
    replacements = json.loads(replacements_json)
    result = docs_edit.batch_replace(doc_id, replacements, suggest=suggest)
    return json.dumps(result, indent=2)


def _load_operations(operations_json: str) -> list:
    operations = json.loads(operations_json)
    return [operations] if isinstance(operations, dict) else operations


@mcp.tool
def docs_format_paragraphs(
    doc_id: str,
    operations_json: str,
    dry_run: bool = False,
) -> str:
    """
    Repair or set paragraph formatting (lists, heading styles, alignment, spacing)
    for many paragraphs at once, atomically in one API call.

    Use this when a document's structure is wrong: bullets applied to every
    paragraph, numbered lists that came out as bullets, headings that are plain
    text, stray indents. Call docs_get first — each paragraph reports its
    "list" (id, level, bullet/numbered), "alignment", "indent_start" and inline
    "formats" — then fix it here. Use dry_run=true to preview the matches.

    Each operation selects paragraphs, then says what to change:

      Selection (anchors are case-insensitive substrings; never character indices):
        from          first paragraph containing this text
        to            last paragraph of the range (inclusive), first match at/after `from`
        match_regex   only paragraphs whose text matches this regex. With it,
                      from/to merely limit the scope (default: whole document).
                      Empty paragraphs never match "." — use "^" to include them.
        A `from` alone (no match_regex) selects just that one paragraph.

      Changes (at least one):
        style                   NORMAL_TEXT, TITLE, SUBTITLE, HEADING_1..HEADING_6
                                (also "H2", "heading 2")
        list                    "none" strips bullets/numbering AND the leftover indent;
                                "bullet"; "numbered"; or a Docs preset such as
                                NUMBERED_UPPERALPHA_ALPHA_ROMAN
        alignment               left | center | right | justified
        reset_indent            true to zero the paragraph indents
        space_above / space_below   points
        line_spacing            percent (100 = single)
        clear_text_formatting   true to reset bold/italic/underline/colour/size/font/link

    Operations apply in order against one snapshot; where several select the same
    paragraph, the later one wins. So "clear everything, then re-apply" works:
      [{"match_regex": ".", "list": "none", "style": "NORMAL_TEXT"},
       {"from": "Introduction", "style": "HEADING_1"},
       {"from": "First step", "to": "Last step", "list": "numbered"}]
    Consecutive paragraphs given the same `list` value become ONE list (numbering
    continues); separate groups restart at 1.

    Args:
        doc_id:          Google Doc ID
        operations_json: JSON array of operations (a single object is also accepted)
        dry_run:         If true, report what would change without editing

    Returns:
        JSON with: ok, dry_run, paragraphs_changed, requests, operations
        (per operation: matched count and a preview of the first matches)
    """
    result = docs_edit.format_paragraphs(doc_id, _load_operations(operations_json), dry_run)
    return json.dumps(result, indent=2)


@mcp.tool
def docs_format_text(
    doc_id: str,
    operations_json: str,
    dry_run: bool = False,
) -> str:
    """
    Apply character-level formatting (bold, italic, underline, strikethrough, font,
    size, colour, highlight, links) to matched text, atomically in one API call.

    Use this to fix or add inline styling that docs_search_replace and the
    markdown-style rich insert cannot reach: un-bold a whole section, restyle
    every "Note:" label, remove stray links, reset text that picked up odd
    formatting. Use dry_run=true to preview the matches.

    Each operation selects text, then says what to change:

      Selection — either by content:
        find          literal text (or a regex with "regex": true)
        occurrence    1 = first match (default), 2 = second, 0 = all matches
        from / to     optionally limit `find` to a paragraph range (anchor text,
                      inclusive); `from` alone means "from there to the end"
      — or by whole paragraphs (omit `find`):
        from / to     paragraphs from `from` through `to` (or just `from`)
        match_regex   only paragraphs whose text matches this regex

      Changes (at least one):
        bold, italic, underline, strikethrough   true or false
        font_family   e.g. "Arial"
        font_size     points
        color         text colour as "#RRGGBB"
        background    highlight colour as "#RRGGBB"
        link          a URL to set, or "" to remove an existing link
        clear         true to first reset all of the above to the style's defaults

    Operations apply in order, so later ones win where they overlap. Example:
      [{"from": "Summary", "to": "Next steps", "clear": true},
       {"find": "Note:", "occurrence": 0, "bold": true, "color": "#B00020"}]

    Args:
        doc_id:          Google Doc ID
        operations_json: JSON array of operations (a single object is also accepted)
        dry_run:         If true, report what would change without editing

    Returns:
        JSON with: ok, dry_run, requests, operations
        (per operation: matched count and a preview of the first matches)
    """
    result = docs_edit.format_text(doc_id, _load_operations(operations_json), dry_run)
    return json.dumps(result, indent=2)


@mcp.tool
def docs_list_suggestions(doc_id: str, include_closed: bool = False) -> str:
    """
    List the suggestions in a Google Doc and exactly what each one changes.

    Covers suggestions made by people in the Docs UI as well as ones made with
    suggest=True. Use the returned ids with docs_review_suggestions.

    Args:
        doc_id:         Google Doc ID
        include_closed: Also list suggestions already accepted or rejected
                        (default False)

    Returns:
        JSON with count and suggestions: id, status, author, created, summary
        (Google's one-line description), changes (each: type insertion |
        deletion | text_style | paragraph_style | bullet, text, context — the
        paragraph it sits in) and replies
    """
    return json.dumps(docs_edit.list_suggestions(doc_id, include_closed), indent=2)


@mcp.tool
def docs_review_suggestions(
    doc_id: str,
    action: Literal["accept", "reject", "delete"],
    suggestion_ids: list[str],
) -> str:
    """
    Accept, reject or delete suggestions in a Google Doc, all in one request.

    accept   Apply the change to the text (needs edit access).
    reject   Throw the change away (edit access, or being its author).
    delete   Withdraw your own suggestion: the text stays as it was, as with reject, but
             the suggestion leaves no record (its author only).

    All the suggestions are processed together: if any ID is wrong, none are.

    Args:
        doc_id:         Google Doc ID
        action:         "accept", "reject" or "delete"
        suggestion_ids: IDs from docs_list_suggestions (or from the suggestion_ids
                        an edit made with suggest=True returned)

    Returns:
        JSON with: ok, action, applied (the IDs Google confirms it processed),
        and unconfirmed for any it did not list
    """
    return json.dumps(docs_edit.review_suggestions(doc_id, action, suggestion_ids), indent=2)


@mcp.tool
def docs_add_comment(
    doc_id: str,
    comment: str,
    anchor_text: str,
    occurrence: int = 1,
    assignee_email: str = "",
) -> str:
    """
    Add a comment anchored to specific text in a Google Doc.

    The comment appears in the Docs UI as a normal inline highlight on the
    matched text, exactly like a comment a person added. Text inside tables can
    be anchored too.

    For a file that is not a Google Doc (a .docx opened in Office editing mode,
    a PDF) the comment is posted on the file through Drive instead. Drive cannot
    anchor it, so it starts with a quote of `anchor_text`, and the result has
    anchored=false and source="drive".

    Args:
        doc_id:      Google Doc ID (from the URL: /document/d/{DOC_ID}/edit)
        comment:     The comment text to post
        anchor_text: Exact text in the document to attach the comment to.
                     Use a short, unique phrase (a few words) for reliable matching.
        occurrence:  Which occurrence of anchor_text to use (default 1 = first).
                     Use 2, 3, etc. if the text appears multiple times.
        assignee_email: Optional email of a user to assign the comment to as an
                     action item (they are notified by Google Docs).

    Returns:
        JSON with: ok, comment_id, anchored_to (matched text), at_index
    """
    result = docs_edit.add_comment(
        doc_id,
        comment,
        anchor_text,
        occurrence,
        assignee_email=assignee_email or None,
    )
    return json.dumps(result, indent=2)


@mcp.tool
def docs_reply_to_comment(doc_id: str, comment_id: str, reply: str) -> str:
    """
    Reply to an existing comment on a Google Doc.

    Args:
        doc_id:     Google Doc ID
        comment_id: ID of the comment to reply to (from docs_read_comments)
        reply:      Reply text to post

    Returns:
        JSON with: ok, reply_id, comment_id, content
    """
    return json.dumps(docs_edit.reply_to_comment(doc_id, comment_id, reply), indent=2)


@mcp.tool
def docs_resolve_comment(doc_id: str, comment_id: str, reply: str = "") -> str:
    """
    Resolve (close) a comment on a Google Doc, optionally with a final reply.

    Args:
        doc_id:     Google Doc ID
        comment_id: ID of the comment to resolve (from docs_read_comments)
        reply:      Optional reply text to post with the resolution

    Returns:
        JSON with: ok, comment_id, resolved
    """
    return json.dumps(docs_edit.resolve_comment(doc_id, comment_id, reply), indent=2)


@mcp.tool
def docs_delete_comment(doc_id: str, comment_id: str) -> str:
    """
    Delete a comment from a Google Doc. Only the comment's author can delete it.

    Args:
        doc_id:     Google Doc ID
        comment_id: ID of the comment to delete

    Returns:
        JSON with: ok, comment_id
    """
    return json.dumps(docs_edit.delete_comment(doc_id, comment_id), indent=2)


@mcp.tool
def docs_read_comments(doc_id: str, include_resolved: bool = False) -> str:
    """
    Read all comments on a Google Doc.

    Returns each comment thread with its content, author, the document text it
    is anchored to, any assignee, its replies, and whether it's resolved.

    For a file that is not a Google Doc (a .docx opened in Office editing mode,
    a PDF) these are the file's Drive comments, and the result has source="drive".

    Args:
        doc_id:           Google Doc ID
        include_resolved: Include resolved comments (default False)

    Returns:
        JSON with count and comments: id, content, author, quoted_text, assignee,
        resolved, created, replies (id, author, content, created)
    """
    return json.dumps(docs_edit.read_comments(doc_id, include_resolved), indent=2)


@mcp.tool
def docs_list(
    query: str = "",
    limit: int = 20,
    folder: str = "",
    modified_after: str = "",
    modified_before: str = "",
    recursive: bool = False,
    include_office_files: bool = False,
    include_text_files: bool = False,
) -> str:
    """
    List Google Docs in Drive, newest change first. Filter by text, by folder, by date, or any mix.

    For "process every doc in folder X changed since Sunday": pass folder="X" and
    modified_after="<Sunday's date>", then work through the returned ids. If "truncated" is
    true, more docs matched than limit: raise limit (up to 1000) so none are missed.

    Args:
        query:           Words in the title or content (Drive full-text search; results
                         then come in relevance order, not by date)
        limit:           Most results to return (default 20, up to 1000)
        folder:          Only docs in this folder: its ID, its Drive link, or its exact name.
                         A name matching several folders is an error that lists them with
                         their parent folder: pass the right one's ID (see docs_find_folders)
        modified_after:  Only docs changed at or after this time: YYYY-MM-DD (00:00 UTC),
                         or a time such as 2026-11-29T09:00:00Z or 2026-11-29T09:00:00+01:00
        modified_before: Only docs changed before this time (same forms)
        recursive:       With folder, also include docs in its subfolders, at any depth
        include_office_files: Also list Word files (.docx/.doc) and PDFs, which docs_get can read
        include_text_files:   Also list Markdown (.md, .markdown) and plain-text (.txt) files,
                              which docs_get can read (read-only)

    Returns:
        JSON with: folder (id, name, webViewLink, or null), count, truncated,
        files [{id, name, mimeType, modifiedTime, createdTime, webViewLink, folder_id}], note?
    """
    return json.dumps(docs_edit.list_docs(
        query, limit, folder, modified_after, modified_before, recursive,
        include_office_files, include_text_files,
    ), indent=2)


@mcp.tool
def docs_find_folders(name: str, limit: int = 20) -> str:
    """
    Find Drive folders by name, to get the ID to pass as docs_list's folder.

    Exact name matches come first; if there are none, folders whose name contains it.
    Each result names the folder it sits in, to tell same-named folders apart.

    Args:
        name:  Folder name, or part of it
        limit: Most folders to return (default 20, up to 100)

    Returns:
        JSON with: count, folders [{id, name, webViewLink, modifiedTime, parent}]
    """
    return json.dumps(docs_edit.find_folders(name, limit), indent=2)


@mcp.tool
def docs_create(title: str, initial_text: str = "") -> str:
    """
    Create a new Google Doc with an optional initial paragraph of text.

    Args:
        title:        Document title
        initial_text: Optional first paragraph content

    Returns:
        JSON with: id, title, webViewLink
    """
    creds = docs_edit._load_creds()
    from googleapiclient.discovery import build

    service = build("docs", "v1", credentials=creds)
    doc = service.documents().create(body={"title": title}).execute()
    doc_id = doc["documentId"]

    if initial_text:
        service.documents().batchUpdate(
            documentId=doc_id,
            body={
                "requests": [{
                    "insertText": {
                        "location": {"index": 1},
                        "text": initial_text,
                    }
                }]
            },
        ).execute()

    return json.dumps({
        "id": doc_id,
        "title": title,
        "webViewLink": f"https://docs.google.com/document/d/{doc_id}/edit",
    }, indent=2)


@mcp.tool
def docs_copy(doc_id: str, name: str = "", folder_id: str = "") -> str:
    """
    Duplicate a document: the same as File > Make a copy in Google Docs.

    Use this to start from a template or a previous version without touching it: copy it,
    then edit the copy with the other docs_* tools using the returned id. The copy keeps
    all content and formatting; comments may not come across (check with docs_read_comments).
    It works on any Drive file (a
    Word file or PDF is copied as it is, not converted: see docs_convert_to_google_doc).

    Args:
        doc_id:    Google Doc ID (or other Drive file ID) to copy
        name:      Title for the copy (default: "Copy of <original's title>")
        folder_id: Drive folder ID to put the copy in (default: beside the original)

    Returns:
        JSON with: ok, id (the copy: use it from now on), name, webViewLink,
        copied_from (id, name, type) and a note
    """
    return json.dumps(docs_edit.copy_doc(doc_id, name, folder_id), indent=2)


@mcp.tool
def docs_convert_to_google_doc(file_id: str, name: str = "") -> str:
    """
    Make a Google Doc from a Word, RTF, OpenDocument, plain-text, HTML or PDF file in Drive.

    Only real Google Docs can be edited or given suggestions. Use this on a .docx first:
    the copy keeps tables, turns Word's tracked changes into suggestions (so they can be
    listed, accepted or rejected) and Word's comments into ordinary comments (so they can
    be replied to and resolved). Then use the returned id with the other docs_* tools.

    The original is left alone and each call makes a new copy next to it. A file that is
    already a Google Doc comes back unchanged (converted=false). A PDF is converted by text
    recognition, so check the result with docs_get.

    Args:
        file_id: Drive file ID of the file to convert (from its URL)
        name:    Title for the copy (default: the original's name without its extension)

    Returns:
        JSON with: ok, converted, id (the Google Doc to use from now on), name,
        webViewLink, converted_from (id, name, type) and a note
    """
    return json.dumps(docs_edit.convert_to_google_doc(file_id, name), indent=2)


def main():
    mcp.run(transport="stdio")


if __name__ == "__main__":
    main()
