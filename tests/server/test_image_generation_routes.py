import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from flask import Flask


SERVER_DIR = Path(__file__).resolve().parents[2] / "server"
if str(SERVER_DIR) not in sys.path:
    sys.path.insert(0, str(SERVER_DIR))

from routes import image_generation_routes


class ImageGenerationRouteTests(unittest.TestCase):
    def setUp(self):
        app = Flask(__name__)
        app.register_blueprint(image_generation_routes.image_generation_bp)
        self.client = app.test_client()

    def test_force_new_chat_is_forwarded_to_chatgpt_dispatch(self):
        with tempfile.TemporaryDirectory() as tmp:
            output_path = str(Path(tmp) / "generated.png")
            with patch.object(
                image_generation_routes.chatgpt_image_harvest,
                "dispatch_i2i_to_chatgpt",
                return_value=(True, "dispatched"),
            ) as dispatch, patch.object(
                image_generation_routes.chatgpt_image_harvest,
                "harvest_image",
                return_value=True,
            ):
                response = self.client.post(
                    "/api/media/generate-image",
                    json={
                        "prompt": "draw a shot",
                        "output_path": output_path,
                        "force_new_chat": False,
                    },
                )

        self.assertEqual(200, response.status_code)
        self.assertFalse(dispatch.call_args.kwargs["force_new_chat"])


if __name__ == "__main__":
    unittest.main()
