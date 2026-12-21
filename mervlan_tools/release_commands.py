"""Shared docs CLI arguments and noninteractive dispatch."""


def register(parser, remote=False):
    group = parser.add_parser('docs', help='Review documentation branch references in the selected checkout')
    actions = group.add_subparsers(dest='docs_action', required=True)
    preview = actions.add_parser('preview', help='Show the unified diff and exact review ID')
    if remote:
        preview.add_argument('name', help='Saved Ubuntu connection')
    preview.add_argument('--branch', required=True)
    if not remote:
        apply = actions.add_parser('apply-fixture', help='Write only the reviewed private two-document ZIP')
        apply.add_argument('--branch', required=True)
        apply.add_argument('--reviewed', required=True, help='Exact SHA-256 ID from docs preview')


def execute(args, backend, config, emit):
    if args.docs_action == 'preview':
        emit(backend.preview_docs(config, args.branch))
    else:
        emit(backend.apply_docs_fixture(config, args.branch, args.reviewed))
    return 0
