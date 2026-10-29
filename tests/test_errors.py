"""errors: the "auth" rule. SolidCraft reads any error whose code is -32000 OR whose message contains "auth" as
"sign-in needed", so every other error must be scrubbed of the substring, links included."""

import unittest

from oscar_solidcraft.errors import (SIGN_IN_REQUIRED, AgentError, InvalidParams, MethodNotFound, SignInRequired,
                                     safe_message)


def solidcraft_sees_sign_in(code: int, message: str) -> bool:
    """SolidCraft's test, verbatim in Python (acp_client.rs:116)."""
    return code == -32000 or "auth" in message.lower()


class SanitizerTest(unittest.TestCase):
    CASES = [
        "Unauthorized",
        "HTTP 401 Unauthorized: authentication_error",
        "OAuth token refused",
        "The author of this file",
        "AUTHORIZATION header missing",
        "see https://app.originshape.design/oauth/authorize?client_id=x for details",
        "redirected to https://auth.example.com/login",
        "authorisation failed; re-authenticate; unauthenticated; authored by Ada",
        "Authority mismatch in https://app.originshape.design/.well-known/oauth-authorization-server",
        "auth",
        "pre_auth_token_xyz",
    ]

    def test_no_auth_survives_anywhere(self):
        for text in self.CASES:
            cleaned = safe_message(text)
            self.assertNotIn("auth", cleaned.lower(), (text, cleaned))
            self.assertFalse(solidcraft_sees_sign_in(402, cleaned), text)
            self.assertTrue(cleaned)

    def test_meaning_is_kept(self):
        self.assertEqual(safe_message("Unauthorized"), "Not allowed")
        self.assertEqual(safe_message("authentication failed"), "sign-in failed")
        self.assertEqual(safe_message("The author of this file"), "The creator of this file")
        # A link loses only its path when the host is fine, and goes entirely when the host itself says "auth".
        self.assertEqual(safe_message("see https://app.originshape.design/oauth/x?y=1 now"),
                         "see https://app.originshape.design now")
        self.assertEqual(safe_message("go to https://auth.example.com/x"), "go to (link removed)")
        self.assertEqual(safe_message("Add more at https://app.originshape.design/billing"),
                         "Add more at https://app.originshape.design/billing")

    def test_text_is_one_clipped_printable_line(self):
        self.assertEqual(safe_message("a\nb\x00\tc"), "a b c")
        self.assertEqual(len(safe_message("x " * 1000, limit=50)), 50 - 1)   # clipped, trailing space stripped
        self.assertTrue(safe_message(""))
        self.assertTrue(safe_message(None))

    def test_only_sign_in_errors_may_say_anything(self):
        sign_in = SignInRequired("Your OriginShape authorization has ended.")
        self.assertEqual((sign_in.code, sign_in.message), (SIGN_IN_REQUIRED, "Your OriginShape authorization has ended."))
        for error in (AgentError(402, "Unauthorized OAuth https://x.example.com/oauth/"), InvalidParams("bad auth"),
                      MethodNotFound("auth/login"), AgentError(-32603, "author")):
            self.assertFalse(solidcraft_sees_sign_in(error.code, error.message), error.message)
            self.assertEqual(error.to_dict(), {"code": error.code, "message": error.message})


if __name__ == "__main__":
    unittest.main()
