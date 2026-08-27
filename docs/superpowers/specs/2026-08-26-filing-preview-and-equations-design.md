# Filing Preview And Equations Design

## Scope

Align the final-draft web view and exported DOCX with the V0.1 filing rules and the
two supplied Chinese patent publication samples. The change covers native equations,
formal paragraph numbering, claim layout, the export action, and removal of the
application-level undo operation.

## Decisions

- Convert LaTeX to MathML with `latex2mathml`, then MathML to native Word OMML with
  `docx-equation`. Support both inline `$...$` and display `$$...$$` equations.
- Fail an export with a precise validation error when an equation cannot be converted;
  never silently ship raw LaTeX as a filing document.
- Keep stored final-draft fields free of generated paragraph numbers. A shared web
  presentation helper applies the same continuous `[0001]` sequence as the DOCX
  exporter across technical field, background, invention content, beneficial effects,
  figure descriptions, and embodiments.
- Treat source line breaks inside claims as semantic feature boundaries only. The read
  view renders a claim number once and lays feature clauses out with controlled patent
  indentation; editing continues to use the stored text.
- Rename the ZIP action to `一键导出` and give it the same primary action class as
  `重新生成终稿`.
- Remove the StageEditor snapshot stack, app-level undo button, and global Cmd/Ctrl+Z
  handler. Native text-input undo and revision-history restoration remain available.

## Verification

- Backend tests inspect exported OOXML for `m:oMath` / `m:oMathPara` and assert that
  formula delimiters are absent from visible DOCX text.
- Frontend tests render formal paragraphs, claim numbering, and the two aligned toolbar
  actions without an undo control.
- A representative formula DOCX is rendered to PNG and every page is inspected.
- The running app is checked at desktop and 375px, 390px, and 430px widths.

