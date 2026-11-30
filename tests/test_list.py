"""Finding documents: by folder (ID, link or name), by date, and folders by name."""

import unittest
from unittest import mock

import docs_edit
from tests.helpers import DocsTestCase, http_error

FOLDER_ID = "1JH7gpTmB4uIbtZXHcelY6mEAUnU2nmII"
FOLDER = {
    "id": FOLDER_ID,
    "name": "Board papers",
    "mimeType": docs_edit.FOLDER_MIME_TYPE,
    "webViewLink": f"https://drive.google.com/drive/folders/{FOLDER_ID}",
}


def doc(doc_id, modified, parent=FOLDER_ID):
    return {
        "id": doc_id,
        "name": f"Doc {doc_id}",
        "mimeType": docs_edit.GOOGLE_DOC_MIME_TYPE,
        "modifiedTime": modified,
        "createdTime": "2026-01-01T00:00:00.000Z",
        "webViewLink": f"https://docs.google.com/document/d/{doc_id}/edit",
        "parents": [parent],
    }


class FakeDrive:
    """
    Answers files().list by calling `answer(q, page_token)` -> (files, next_token),
    and files().get from a dict of id -> metadata (missing ids raise 404).
    """

    def __init__(self, drive: mock.MagicMock, answer, known: dict):
        self.list_calls: list = []
        self.answer = answer
        self.known = known
        drive.files.return_value.list.side_effect = self._list
        drive.files.return_value.get.side_effect = self._get

    def _list(self, **kwargs):
        self.list_calls.append(kwargs)
        files, token = self.answer(kwargs["q"], kwargs.get("pageToken"))
        request = mock.MagicMock()
        request.execute.return_value = {"files": files, **({"nextPageToken": token} if token else {})}
        return request

    def _get(self, fileId, **kwargs):
        request = mock.MagicMock()
        if fileId in self.known:
            request.execute.return_value = self.known[fileId]
        else:
            request.execute.side_effect = http_error(404, "File not found")
        return request

    def doc_queries(self):
        return [c for c in self.list_calls if "application/vnd.google-apps.document" in c["q"]]


class ListDocsTest(DocsTestCase):
    def fake(self, answer, known=None):
        return FakeDrive(self.drive, answer, {FOLDER_ID: FOLDER, **(known or {})})

    def test_with_no_filters_all_google_docs_come_newest_first(self):
        drive = self.fake(lambda q, t: ([doc("a", "2026-11-30T10:00:00Z")], None))

        result = docs_edit.list_docs()

        (call,) = drive.list_calls
        self.assertEqual(call["q"], "trashed=false and (mimeType='application/vnd.google-apps.document')")
        self.assertEqual(call["orderBy"], "modifiedTime desc")
        self.assertEqual(call["corpora"], "allDrives")
        self.assertTrue(call["includeItemsFromAllDrives"])
        self.assertTrue(call["supportsAllDrives"])
        self.assertEqual(result["folder"], None)
        self.assertEqual(result["count"], 1)
        self.assertFalse(result["truncated"])
        self.assertEqual(result["files"][0]["folder_id"], FOLDER_ID)
        self.assertNotIn("parents", result["files"][0])

    def test_a_folder_link_limits_the_list_to_that_folder(self):
        drive = self.fake(lambda q, t: ([doc("a", "2026-11-30T10:00:00Z")], None))

        result = docs_edit.list_docs(folder=f"https://drive.google.com/drive/u/2/folders/{FOLDER_ID}")

        self.assertIn(f"('{FOLDER_ID}' in parents)", drive.doc_queries()[0]["q"])
        self.assertEqual(result["folder"], {"id": FOLDER_ID, "name": "Board papers", "webViewLink": FOLDER["webViewLink"]})

    def test_a_folder_id_works_too(self):
        drive = self.fake(lambda q, t: ([], None))

        docs_edit.list_docs(folder=FOLDER_ID)

        self.assertIn(f"'{FOLDER_ID}' in parents", drive.doc_queries()[0]["q"])

    def test_a_link_to_a_folder_that_cannot_be_seen_says_so(self):
        self.fake(lambda q, t: ([], None))

        with self.assertRaisesRegex(ValueError, "cannot see it"):
            docs_edit.list_docs(folder="https://drive.google.com/drive/folders/1missingFolderId123")

    def test_a_file_is_not_accepted_as_a_folder(self):
        self.fake(lambda q, t: ([], None), {"1aDocNotAFolder12345": {"id": "x", "name": "Notes", "mimeType": docs_edit.GOOGLE_DOC_MIME_TYPE}})

        with self.assertRaisesRegex(ValueError, "is a file, not a folder"):
            docs_edit.list_docs(folder="1aDocNotAFolder12345")

    def test_a_folder_name_matching_one_folder_is_used(self):
        def answer(q, t):
            if "name = 'Board papers'" in q:
                return [FOLDER], None
            return [doc("a", "2026-11-30T10:00:00Z")], None

        drive = self.fake(answer)

        result = docs_edit.list_docs(folder="Board papers")

        self.assertEqual(result["folder"]["id"], FOLDER_ID)
        self.assertIn(f"'{FOLDER_ID}' in parents", drive.doc_queries()[0]["q"])

    def test_a_name_with_no_exact_match_falls_back_to_contains(self):
        def answer(q, t):
            if "name contains 'Board'" in q:
                return [FOLDER], None
            return [], None

        drive = self.fake(answer)

        result = docs_edit.list_docs(folder="Board")

        self.assertEqual(result["folder"]["id"], FOLDER_ID)
        self.assertIn("name = 'Board'", drive.list_calls[0]["q"])

    def test_an_ambiguous_folder_name_lists_the_candidates_with_their_parents(self):
        twins = [
            {"id": "f1", "name": "Minutes", "parents": ["p1"]},
            {"id": "f2", "name": "Minutes", "parents": ["p2"]},
        ]
        drive = self.fake(
            lambda q, t: (twins, None) if "name = 'Minutes'" in q else ([], None),
            {"p1": {"name": "2025"}, "p2": {"name": "2026"}},
        )

        with self.assertRaises(ValueError) as caught:
            docs_edit.list_docs(folder="Minutes")

        message = str(caught.exception)
        self.assertIn('2 folders match "Minutes"', message)
        self.assertIn('"id": "f1"', message)
        self.assertIn('"parent": "2026"', message)
        self.assertEqual(drive.doc_queries(), [])

    def test_an_unknown_folder_name_points_to_find_folders(self):
        self.fake(lambda q, t: ([], None))

        with self.assertRaisesRegex(ValueError, "docs_find_folders"):
            docs_edit.list_docs(folder="Nowhere")

    def test_dates_become_utc_times_in_the_query(self):
        drive = self.fake(lambda q, t: ([], None))

        docs_edit.list_docs(modified_after="2026-11-29", modified_before="2026-11-30T09:30:00+01:00")

        q = drive.list_calls[0]["q"]
        self.assertIn("modifiedTime >= '2026-11-29T00:00:00Z'", q)
        self.assertIn("modifiedTime < '2026-11-30T08:30:00Z'", q)

    def test_a_date_that_is_not_a_date_is_refused_before_drive_is_asked(self):
        drive = self.fake(lambda q, t: ([], None))

        with self.assertRaisesRegex(ValueError, 'modified_after="last sunday" is not a date'):
            docs_edit.list_docs(modified_after="last sunday")
        self.assertEqual(drive.list_calls, [])

    def test_search_text_is_quoted_safely_and_not_sorted(self):
        drive = self.fake(lambda q, t: ([], None))

        docs_edit.list_docs(query="O'Brien's \\ notes")

        call = drive.list_calls[0]
        self.assertIn("fullText contains 'O\\'Brien\\'s \\\\ notes'", call["q"])
        # Drive refuses orderBy together with full-text search.
        self.assertNotIn("orderBy", call)

    def test_pages_are_followed_until_the_limit_and_truncation_is_reported(self):
        pages = {None: ([doc("a", "3"), doc("b", "2")], "next"), "next": ([doc("c", "1")], "more")}
        drive = self.fake(lambda q, t: pages[t])

        result = docs_edit.list_docs(limit=3)

        self.assertEqual([f["id"] for f in result["files"]], ["a", "b", "c"])
        self.assertEqual([c["pageSize"] for c in drive.list_calls], [3, 1])
        self.assertTrue(result["truncated"])
        self.assertIn("limit=3", result["note"])

    def test_everything_fits_so_nothing_is_truncated(self):
        self.fake(lambda q, t: ([doc("a", "1")], None))

        result = docs_edit.list_docs(limit=5)

        self.assertFalse(result["truncated"])
        self.assertNotIn("note", result)

    def test_recursive_includes_docs_in_subfolders_at_any_depth(self):
        def answer(q, t):
            if "mimeType='application/vnd.google-apps.folder'" in q:
                if f"'{FOLDER_ID}' in parents" in q:
                    return [{"id": "sub1"}, {"id": "sub2"}], None
                if "'sub1' in parents" in q:
                    return [{"id": "deep"}], None
                return [], None
            return [doc("a", "2026-11-28T00:00:00Z", "deep"), doc("b", "2026-11-30T00:00:00Z")], None

        drive = self.fake(answer)

        result = docs_edit.list_docs(folder=FOLDER_ID, recursive=True)

        q = drive.doc_queries()[0]["q"]
        for folder_id in (FOLDER_ID, "sub1", "sub2", "deep"):
            self.assertIn(f"'{folder_id}' in parents", q)
        self.assertEqual([f["folder_id"] for f in result["files"]], ["deep", FOLDER_ID])

    def test_recursive_needs_a_folder(self):
        with self.assertRaisesRegex(ValueError, "needs a folder"):
            docs_edit.list_docs(recursive=True)

    def test_a_shared_drive_folder_is_searched_within_that_drive(self):
        shared = {**FOLDER, "driveId": "0AsharedDrive"}
        drive = self.fake(lambda q, t: ([], None), {FOLDER_ID: shared})

        docs_edit.list_docs(folder=FOLDER_ID)

        call = drive.doc_queries()[0]
        self.assertEqual(call["corpora"], "drive")
        self.assertEqual(call["driveId"], "0AsharedDrive")

    def test_office_files_and_pdfs_are_included_on_request(self):
        drive = self.fake(lambda q, t: ([], None))

        docs_edit.list_docs(include_office_files=True)

        q = drive.list_calls[0]["q"]
        for mime_type in docs_edit.READABLE_MIME_TYPES:
            self.assertIn(f"mimeType='{mime_type}'", q)

    def test_text_files_are_included_on_request(self):
        drive = self.fake(lambda q, t: ([], None))

        docs_edit.list_docs(include_text_files=True)

        q = drive.list_calls[0]["q"]
        for mime_type in ("text/plain", "text/markdown", "text/x-markdown", "application/octet-stream"):
            self.assertIn(f"mimeType='{mime_type}'", q)
        self.assertIn(f"mimeType='{docs_edit.GOOGLE_DOC_MIME_TYPE}'", q)

    def test_untyped_files_are_kept_only_when_their_name_says_markdown_or_text(self):
        def file(name, mime_type):
            return {**doc(name, "2026-11-30T00:00:00Z"), "name": name, "mimeType": mime_type}

        listed = [
            file("a.md", "application/octet-stream"),
            file("b.MARKDOWN", "application/octet-stream"),
            file("photo.heic", "application/octet-stream"),
            file("c.txt", "application/octet-stream"),
            file("notes", "text/markdown"),
            file("Plan", docs_edit.GOOGLE_DOC_MIME_TYPE),
        ]
        self.fake(lambda q, t: (listed, None))

        result = docs_edit.list_docs(include_text_files=True)

        self.assertEqual([f["name"] for f in result["files"]], ["a.md", "b.MARKDOWN", "c.txt", "notes", "Plan"])

    def test_text_files_are_not_listed_unless_asked_for(self):
        drive = self.fake(lambda q, t: ([], None))

        docs_edit.list_docs()

        self.assertNotIn("text/", drive.list_calls[0]["q"])
        self.assertNotIn("octet-stream", drive.list_calls[0]["q"])

    def test_skipping_untyped_files_reads_a_bounded_number_of_pages(self):
        junk = [{**doc("x", "1"), "name": "x.bin", "mimeType": "application/octet-stream"}]
        drive = self.fake(lambda q, t: (junk, "more"))

        result = docs_edit.list_docs(include_text_files=True)

        self.assertEqual(len(drive.list_calls), docs_edit.MAX_FILTERED_PAGES)
        self.assertEqual(result["files"], [])
        self.assertTrue(result["truncated"])


class FindFoldersTest(DocsTestCase):
    def test_folders_come_back_with_the_name_of_their_parent(self):
        drive = FakeDrive(
            self.drive,
            lambda q, t: ([{**FOLDER, "parents": ["p1"], "modifiedTime": "2026-11-01T00:00:00Z"}], None)
            if "name = 'Board papers'" in q else ([], None),
            {"p1": {"name": "Governance"}},
        )

        result = docs_edit.find_folders("Board papers")

        self.assertEqual(result["count"], 1)
        self.assertEqual(result["folders"][0]["id"], FOLDER_ID)
        self.assertEqual(result["folders"][0]["parent"], "Governance")
        self.assertIn(f"mimeType='{docs_edit.FOLDER_MIME_TYPE}'", drive.list_calls[0]["q"])

    def test_a_blank_name_is_refused(self):
        with self.assertRaisesRegex(ValueError, "name is required"):
            docs_edit.find_folders("  ")


if __name__ == "__main__":
    unittest.main()
