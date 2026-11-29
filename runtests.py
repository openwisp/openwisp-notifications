#!/usr/bin/env python
# -*- coding: utf-8 -*-

"""Run the standard tests or a validated focused Django test."""

import os
import sys

import pytest

from openwisp_utils.test.runner import (
    InvalidTestArgument,
    compile_test_label_pattern,
    prepare_focused_django_tests,
    prepare_focused_pytest_tests,
    validate_test_labels,
)

sys.path.insert(0, "tests")
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "openwisp2.settings")


def run_focused_tests(arguments):
    import django

    sample_modules = (
        "openwisp2.sample_notifications.tests.test_django",
        "openwisp2.sample_notifications.tests.test_websockets",
    )
    pattern = compile_test_label_pattern(
        module_roots=("openwisp_notifications.tests",), exact_modules=sample_modules
    )
    pytest_modules = {
        "openwisp_notifications.tests.test_websockets": (
            "openwisp_notifications/tests/test_websockets.py"
        ),
        "openwisp2.sample_notifications.tests.test_websockets": (
            "tests/openwisp2/sample_notifications/tests/test_websockets.py"
        ),
    }
    allowed_flags = ("--failfast", "--noinput")
    try:
        labels = prepare_focused_django_tests(
            arguments, pattern, sample_modules, allowed_flags
        )
        flags = [argument for argument in arguments if argument in allowed_flags]
        nodes = prepare_focused_pytest_tests(labels, flags, pytest_modules)
        if nodes is not None:
            return pytest.main(nodes)
        django.setup()
        validate_test_labels(labels)
    except InvalidTestArgument as error:
        print(error, file=sys.stderr)
        sys.exit(2)


if __name__ == "__main__":
    from django.core.management import execute_from_command_line

    if sys.argv[1:2] == ["--focused"]:
        result = run_focused_tests(sys.argv[2:])
        if result is not None:
            sys.exit(result)
        execute_from_command_line(sys.argv)
        sys.exit(0)

    args = sys.argv
    args.insert(1, "test")
    if not os.environ.get("SAMPLE_APP", False):
        args.insert(2, "openwisp_notifications")
        app_dir = ["openwisp_notifications"]
    else:
        args.insert(2, "openwisp2")
        app_dir = ["tests", "openwisp2", "sample_notifications"]
    execute_from_command_line(args)
    sys.exit(pytest.main([os.path.join(*app_dir, "tests", "test_websockets.py")]))
