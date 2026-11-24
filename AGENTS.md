# OpenGuard Kids v2 — current task

This is the active application, isolated from the legacy source in the parent folder.
The user's requirements and implementation brief supersedes the earlier UI-only constraints here.
Read docs/requirements/MoTa_Doan_QLyViecSuDungPCCuaTre.docx before changing functionality.

- Keep React/TypeScript on Vercel, Supabase Auth/PostgreSQL/Realtime/Edge Functions, and the Python Windows Agent with SQLite. Start with Supabase local.
- Preserve the existing Liquid Glass design and the separate browser demo. Real operations must use the real API and must never fall back to fabricated demo success.
- Supabase Auth bcrypt is an explicitly accepted exception to the DOCX Argon2id/scrypt requirement. Other security acceptance criteria still require verification.
- Never expose service-role keys or device credentials to the frontend. Keep local secrets out of Git.
- Use Archify when available for implemented architecture and network flows. Distinguish source implementation from deployment and measured acceptance.
- Do not alter host DNS, install services, or apply Windows enforcement as a side effect of normal tests. System changes need explicit CLI actions, diagnostics, saved configuration and rollback.

- Create a fresh React/TypeScript/Vite/Tailwind/Liquefy interface. Do not copy legacy layouts, styles or image references.
- Implement all seven parent desktop pages, five functional mobile dock destinations and three child screens.
- Keep shared demo state, localStorage persistence and same-origin cross-tab synchronization. Integrate real services through a separate data path.
- Verify Liquefy APIs using MCP. Keep WebGL and unnecessary ornaments off, support reduced motion.
- No whole-page overflow at1440×900,1920×1080,1536×864 parent,393×852 mobile,480×600 child. Paginate long lists. Smaller/zoomed views may scroll accessibly.
- Run functional browser checks, TypeScript, lint and build. No intermediate screenshots. Capture only3 final PNGs in this project's ui-review/.
- Keep edits within this repository.
