Requirements: Python 3.7.4

Install the robodk package of this repository in editable mode, so the tests (and any script you run with this Python)
use the code in the repository rather than a copy installed from PyPI or bundled with RoboDK:

pip install -e ..

(run from this folder; from the repository root: pip install -e Python/)
The test modules also put the repository first on sys.path, so they test the repository even without this step.

additional modules needed:
nose2 (test runner)
nose2-html-report (html test report)
parameterized (parameterized test cases)

pip install nose2
pip install nose2-html-report
pip install parameterized

run pure python unittests:

> python -m unittest -v

run html runner:
> runTests.cmd

runTests.cmd:
python -m nose2
report.html


nose2 config file (nose2.cfg):
[unittest]
plugins = nose2_html_report.html_report

[html-report]
always-on = True



