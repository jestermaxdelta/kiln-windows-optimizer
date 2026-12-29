"""Only the test workflow adds this hook. Normal builds have no lab entry point."""

import sys

if sys.argv[1:] == ["--hosted-check"]:
    import hosted_checks

    sys.exit(hosted_checks.main())
