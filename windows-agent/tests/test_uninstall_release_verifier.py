"""Command parsing only; never starts the registered uninstaller."""

from pathlib import Path
from unittest import TestCase
from verify_uninstall_release import command_is_canonical


class UninstallCommandScopeTests(TestCase):
    def test_quoted_canonical_command_is_valid(self):
        self.assertTrue(command_is_canonical('"C:\\Program Files\\OpenGuardKids\\unins000.exe"', Path("C:/Program Files/OpenGuardKids")))

    def test_foreign_executable_is_rejected(self):
        self.assertFalse(command_is_canonical('"C:\\Users\\Public\\unins000.exe"', Path("C:/Program Files/OpenGuardKids")))

    def test_relative_executable_is_rejected(self):
        self.assertFalse(command_is_canonical('unins000.exe', Path("C:/Program Files/OpenGuardKids")))

    def test_extra_command_or_argument_is_rejected(self):
        self.assertFalse(command_is_canonical('"C:\\Program Files\\OpenGuardKids\\unins000.exe" /OTHER', Path("C:/Program Files/OpenGuardKids")))

    def test_different_installed_component_is_rejected(self):
        self.assertFalse(command_is_canonical('"C:\\Program Files\\OpenGuardKids\\OpenGuardKidsAdmin.exe"', Path("C:/Program Files/OpenGuardKids")))
