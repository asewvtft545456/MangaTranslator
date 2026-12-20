from PyQt5.QtCore import QRunnable, pyqtSignal, QObject, QRectF, QPointF
import cv2
import json
import math
import os
import tempfile
import langid
import numpy as np
from deep_translator import MyMemoryTranslator
import deepl
from Configer import Settings
from loguru import logger
from PIL import Image
from Translation import MangaBag
try:
    import translators.server as ts
except ModuleNotFoundError:
    import translators as ts

class Worker(QObject):
    result = pyqtSignal(object)
    finished = pyqtSignal()
    progress = pyqtSignal(int)
    error = pyqtSignal(str)

class ManualTranslation(QRunnable):
    def __init__(self, dictionary, mocr, translator, language, width, height, retranslate=False):
        super(ManualTranslation, self).__init__()
        self.manualRect = dictionary
        self.mocr = mocr
        self.translator = translator
        self.width = width
        self.height = height
        self.source = None if language == "auto" else language
        self.dictionary = {}
        self.signals = Worker()
        self.setting = Settings()
        self.retrans = retranslate
        self.scaleDict = {}
        self.cohere = MangaBag()

    def crop(self, formatted, temp_dir):
        newDict = {}
        num = 0
        self.scaleDict = {}
        self.dictionary = {}

        if self.width <= 0 or self.height <= 0:
            raise ValueError("The image canvas has invalid dimensions.")

        for img, rectangles in formatted.items():
            image = cv2.imread(img, cv2.IMREAD_COLOR)
            if image is None:
                raise OSError(f"Could not read image: {img}")

            image_height, image_width = image.shape[:2]
            scale_x = image_width / self.width
            scale_y = image_height / self.height
            page_rectangles = []
            newDict[img] = []
            self.dictionary[img] = img

            for rectangle in rectangles:
                x, y, rect_width, rect_height = rectangle.getRect()
                x1 = max(0, min(image_width, math.floor(x * scale_x)))
                y1 = max(0, min(image_height, math.floor(y * scale_y)))
                x2 = max(0, min(image_width, math.ceil((x + rect_width) * scale_x)))
                y2 = max(0, min(image_height, math.ceil((y + rect_height) * scale_y)))
                page_rectangle = QRectF(QPointF(x1, y1), QPointF(x2, y2))
                page_rectangle.shape = getattr(rectangle, "shape", "rectangle")
                page_rectangles.append(page_rectangle)

                if x2 <= x1 or y2 <= y1:
                    logger.warning("Skipping empty manual selection on {}", img)
                    newDict[img].append(None)
                    continue

                crop = image[y1:y2, x1:x2]
                if getattr(rectangle, "shape", "rectangle") == "ellipse":
                    mask = np.zeros(crop.shape[:2], dtype=np.uint8)
                    center = (crop.shape[1] // 2, crop.shape[0] // 2)
                    axes = (max(1, crop.shape[1] // 2), max(1, crop.shape[0] // 2))
                    cv2.ellipse(mask, center, axes, 0, 0, 360, 255, -1)
                    masked_crop = np.full_like(crop, 255)
                    cv2.copyTo(crop, mask, masked_crop)
                    crop = masked_crop

                crop_path = os.path.join(temp_dir, f"manualRect{num}.jpg")
                if not cv2.imwrite(crop_path, crop):
                    raise OSError(f"Could not write OCR crop: {crop_path}")
                newDict[img].append(crop_path)
                num += 1

            self.scaleDict[img] = page_rectangles

        return newDict
    
    def get_text(self, mocr, diction):
        dict1 = {}
        for page, crops in diction.items():
            texts = []
            for crop_path in crops:
                if crop_path is None:
                    texts.append("")
                    continue
                try:
                    with Image.open(crop_path) as image:
                        text = mocr(image)
                    texts.append(text.strip() if text else "")
                except Exception:
                    logger.exception("Manual OCR failed for {}", crop_path)
                    texts.append("")
            dict1[page] = texts
        return dict1

    
    def translate(self, original, name, langauge):
        newDict = {}
        if name not in {"DeepL", "MyMemory", "Google", "Bing", "Youdao", "Cohere"}:
            raise ValueError(f"Unsupported translation provider: {name}")

        pages = list(original.items())
        for page_index, (key, texts) in enumerate(pages):
            translated = [""] * len(texts)
            valid_texts = [
                (index, str(text).strip())
                for index, text in enumerate(texts)
                if text is not None and str(text).strip()
            ]
            lines = [text for _, text in valid_texts]

            if name == "Cohere":
                translated_lines = self.manual_cohere(lines)
            elif name == "DeepL":
                translated_lines = [
                    deepl.translate(source_language="JA", target_language="EN", text=text)
                    for text in lines
                ]
            elif name == "MyMemory":
                translated_lines = [
                    MyMemoryTranslator(source="ja", target="en").translate(text)
                    for text in lines
                ]
            elif name == "Google":
                translated_lines = [str(ts.google(text)) for text in lines]
            elif name == "Bing":
                translated_lines = [str(ts.bing(text)) for text in lines]
            else:
                translated_lines = [str(ts.youdao(text)) for text in lines]

            if len(translated_lines) != len(valid_texts):
                raise RuntimeError(f"{name} returned an unexpected number of translations.")
            for (index, _), translated_text in zip(valid_texts, translated_lines):
                translated[index] = str(translated_text)

            newDict[key] = translated
            if self.retrans and pages:
                self.signals.progress.emit(int(100 * (page_index + 1) / len(pages)))
        return newDict
    
    def manual_cohere(self, need_translate):
        if not need_translate:
            return []

        japanese_text = {
            f"image{index}": text for index, text in enumerate(need_translate)
        }
        translation_request = f"""
Translate these Japanese manga text regions into English, using the other regions as context.
Return only a JSON object with the same keys and one translated string per key:
{json.dumps(japanese_text, ensure_ascii=False)}
"""
        result = self.cohere.call_cohere(translation_request)
        response = result.strip()
        if response.startswith("```"):
            response = response.strip("`")
            if response.startswith("json"):
                response = response[4:].strip()

        try:
            final = json.loads(response)
        except (json.JSONDecodeError, TypeError):
            logger.warning("Cohere returned invalid JSON; translating manual regions individually.")
            final = {}

        if not isinstance(final, dict):
            logger.warning("Cohere returned a non-object; translating manual regions individually.")
            final = {}

        translations = []
        for key, text in japanese_text.items():
            translated_text = final.get(key)
            if not isinstance(translated_text, str) or not translated_text.strip():
                translated_text = self.cohere.call_cohere(
                    f"Translate this Japanese manga text into English. "
                    f"Return only the translation:\n{text}"
                )
            translated_text = translated_text.strip()
            if not translated_text:
                raise RuntimeError(f"Cohere returned an empty translation for {key}.")
            translations.append(translated_text)
        return translations
        


    
    def formatDict(self):
        num = 0
        listDict = {}
        for x in self.manualRect:
            newDict = {}
            for value in self.manualRect[x]:
                a, b, c, d = value.getRect()
                newDict[f"image{num}"] = [(a, b), (c, d)]
                num += 1
            listDict[x] = newDict
        return listDict
    
    def run(self):
        try:
            if self.retrans:
                if self.source is None:
                    for texts in self.manualRect.values():
                        detected = next((text.strip() for text in texts if text and text.strip()), None)
                        if detected:
                            self.source = langid.classify(detected)[0]
                            break
                translated = self.translate(self.manualRect, self.translator, self.source)
                self.signals.result.emit(translated)
                return

            if not any(self.manualRect.values()):
                raise ValueError("Draw at least one selection around text before translating.")

            os.makedirs(self.setting.cropText, exist_ok=True)
            with tempfile.TemporaryDirectory(
                prefix="manual_", dir=self.setting.cropText
            ) as temp_dir:
                crop_text = self.crop(self.manualRect, temp_dir)
                self.signals.progress.emit(33)
                japanese = self.get_text(self.mocr, crop_text)
                self.signals.progress.emit(66)

                if not any(text.strip() for texts in japanese.values() for text in texts):
                    raise ValueError("No text was recognized in the selected regions.")

                if self.source is None:
                    for texts in japanese.values():
                        detected = next((text.strip() for text in texts if text and text.strip()), None)
                        if detected:
                            self.source = langid.classify(detected)[0]
                            break

                translated = self.translate(japanese, self.translator, self.source)
                self.signals.progress.emit(100)
                self.signals.result.emit(
                    (self.dictionary, translated, japanese, self.scaleDict)
                )
        except Exception as error:
            logger.exception("Manual translation failed")
            self.signals.error.emit(str(error))
        finally:
            self.signals.finished.emit()