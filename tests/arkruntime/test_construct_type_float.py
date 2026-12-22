import struct
import unittest
from typing import List, Union
from unittest.mock import patch

from typing_extensions import Annotated

from volcenginesdkarkruntime import _models


class FloatSubclass(float):
    pass


class EmbeddingModel(_models.BaseModel):
    embedding: List[float]


class TestConstructTypeFloat(unittest.TestCase):
    def test_native_float_skips_typing_reflection(self):
        values = [1.25, -0.0, float("nan"), float("inf"), -float("inf"), 5e-324]
        with patch.object(_models, "is_annotated_type", side_effect=AssertionError), \
                patch.object(_models, "get_origin", side_effect=AssertionError), \
                patch.object(_models, "get_args", side_effect=AssertionError):
            for value in values:
                with self.subTest(value=value):
                    result = _models.construct_type(type_=float, value=value)
                    self.assertIs(result, value)
                    self.assertEqual(struct.pack("!d", result), struct.pack("!d", value))

    def test_non_native_values_keep_existing_behavior(self):
        subclass = FloatSubclass(1.25)
        for value in [2, True, 2**53 + 1, "1.25", None, subclass]:
            with self.subTest(value=value):
                with patch.object(_models, "get_origin", wraps=_models.get_origin) as origin:
                    result = _models.construct_type(type_=float, value=value)
                    self.assertTrue(origin.called)
                if isinstance(value, int) and float(value) == value:
                    self.assertIs(type(result), float)
                    self.assertEqual(result, float(value))
                else:
                    self.assertIs(result, value)

    def test_other_target_types_keep_existing_path(self):
        for target in [int, Annotated[float, "coordinate"], Union[int, float]]:
            with self.subTest(target=target):
                with patch.object(_models, "get_origin", wraps=_models.get_origin) as origin:
                    result = _models.construct_type(type_=target, value=1.25)
                    self.assertTrue(origin.called)
                if target == Union[int, float] and not _models.PYDANTIC_V2:
                    self.assertIs(type(result), int)
                    self.assertEqual(result, 1)
                else:
                    self.assertIs(type(result), float)
                    self.assertEqual(result, 1.25)

    def test_embedding_model_preserves_mixed_coordinates_and_extra_fields(self):
        value = 1.25
        result = _models.construct_type(
            type_=EmbeddingModel,
            value={"embedding": [value, 2, True, "2", None], "extra": "preserved"},
        )
        self.assertIsInstance(result, EmbeddingModel)
        self.assertIs(result.embedding[0], value)
        self.assertEqual(result.embedding, [value, 2.0, 1.0, "2", None])
        self.assertIs(type(result.embedding[1]), float)
        self.assertIs(type(result.embedding[2]), float)
        self.assertEqual(result.extra, "preserved")


if __name__ == "__main__":
    unittest.main()
