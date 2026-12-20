import cv2
import math
import numpy as np
from deep_translator import MyMemoryTranslator
from loguru import logger
import time
import deepl
import os
import easyocr
from PIL import Image, ImageDraw, ImageFont
import cohere
import ast
try:
    import translators.server as ts
except ModuleNotFoundError:
    import translators as ts

class MangaBag:

    def __init__(self):
        self._easyocr_reader = None
        self._render_fonts = {}
    
    def chronos(func):
        def get_time(*args, **kawrgs):
            start = time.time()
            x = func(*args, **kawrgs)
            end = time.time()
            name = ""
            if "get_text" in str(func):
                name = "EasyOcr"
            elif "get_japanese" in str(func):
                name = "MangaOcr"
            else:
                name = "Translator"
            logger.info("{} took {} seconds".format(name, (end-start)))
            return x
        return get_time
    
    def getFontSizeThickness(self,img):
        FONT_SCALE = 6e-4  # Adjust for larger font size in all images
        THICKNESS_SCALE = 5e-4  # Adjust for larger thickness in all images

        img = cv2.imread(img)
        height, width, _ = img.shape

        font_scale = min(width, height) * FONT_SCALE
        thickness = math.ceil(min(width, height) * THICKNESS_SCALE)
        return (font_scale, thickness)
    
    def get_japanese(self, image, mocr, diction, direct):
        if diction == {}:
            return {}
        newList = {}
        for x in diction:
            cropped_image = image[abs(diction[x][0][1]):abs(diction[x][1][1]), abs(diction[x][0][0]):abs(diction[x][1][0])]
            try:
                pil_image = Image.fromarray(cropped_image)
                text = mocr(pil_image).strip()
                if text:
                    newList[x] = text
            except:
                logger.exception("Failed MangaOCR cropping or recognition")
        return newList

    def get_text(self, image):
        if self._easyocr_reader is None:
            self._easyocr_reader = easyocr.Reader(["ja"], gpu=False)

        result = self._easyocr_reader.readtext(
            image, paragraph=False
        )
        height, width = image.shape[:2]
        candidates = []

        for detection in result:
            if len(detection) != 3:
                logger.warning("Skipping malformed EasyOCR detection: {}", detection)
                continue
            bbox, _, _ = detection
            if len(bbox) != 4 or any(len(point) < 2 for point in bbox):
                continue

            xs = [float(point[0]) for point in bbox]
            ys = [float(point[1]) for point in bbox]
            x1 = max(0, min(width, math.floor(min(xs))))
            y1 = max(0, min(height, math.floor(min(ys))))
            x2 = max(0, min(width, math.ceil(max(xs))))
            y2 = max(0, min(height, math.ceil(max(ys))))
            if x2 <= x1 or y2 <= y1:
                continue

            box = (x1, y1, x2, y2)
            area = (x2 - x1) * (y2 - y1)
            candidates.append((len(candidates), box, area))

        kept = []
        kept_indices = set()
        for index, box, _ in sorted(candidates, key=lambda item: item[2], reverse=True):
            x1, y1, x2, y2 = box
            duplicate = False
            for _, other in kept:
                ox1, oy1, ox2, oy2 = other
                intersection = max(0, min(x2, ox2) - max(x1, ox1))
                intersection *= max(0, min(y2, oy2) - max(y1, oy1))
                union = ((x2 - x1) * (y2 - y1)) + ((ox2 - ox1) * (oy2 - oy1)) - intersection
                if union and intersection / union >= 0.9:
                    duplicate = True
                    break
            if not duplicate:
                kept.append((index, box))
                kept_indices.add(index)

        myDict = {}
        for index, box, _ in candidates:
            if index in kept_indices:
                x1, y1, x2, y2 = box
                myDict[f"image{len(myDict)}"] = [(x1, y1), (x2, y2)]
        return myDict
    
    def cohere(self, japanese_text, text_location):
        translation_request = f"""
                    translate the following text, extracted from a manga, with as much context as you can gather from the other japanese text
                    and from any other context you can gather.
                    Return in the format you received with the english translation:
                    {japanese_text}
                    Use the following below to know where the text bubble are to help you translate:
                    {text_location}
                    DO NOT ADD ANY ELSE. ONLY RETURN THE FORMAT I ASKED YOU TO.
                    MAKE SURE THE NUMBER OF LINES OF YOUR OUTPUT IS EQUAL TO THE INPUT I GIVE YOU.
                    Make sure the output is in the correct syntax so it can be converted to a dictionary using ast.literal_eval().
                    Make sure it won't cause a keyError. I want the key of the return dictionalry to have double quotes in stead of single quotes.
                    """
        result = self.call_cohere(translation_request)
        try:
            data_dict = ast.literal_eval(result)
        except SyntaxError:
            logger.error("SYNTAX ERROR!!!")
            data_dict = {}
            for key in japanese_text:
                context = f"""
                Use the following extracted from a manga as context to translate a sentence.
                context:
                text :{japanese_text}\n
                location of that text: {text_location}\n
                Sentence to translate: {japanese_text[key]}
                RETURN only the translated sentence nothing else.
                """
                data_dict[key] = self.call_cohere(context)


        if len(data_dict) < len(japanese_text):
            logger.error("KEY ERROR!!!")
            for jt in japanese_text:
                if jt not in data_dict:
                    fix_key = f"""
                    Translate the following line to english.
                    sentence to translate: {japanese_text[jt]}
                    use the text below as context to help you translate:
                    {data_dict}
                    Return only the translated sentence. nothing else
                    """
                    data_dict[jt] = self.call_cohere(fix_key)


        return data_dict
    
    def call_cohere(self, request):
        api_key = os.getenv("COHERE_API_KEY")
        if not api_key:
            raise RuntimeError("Set the COHERE_API_KEY environment variable to use Cohere.")
        co = cohere.ClientV2(api_key)
        response = co.chat(
            model="command-a-translate-08-2025",
            messages=[
                {
                    "role": "user",
                    "content": f"""
                    {request}
                    """
                }
            ]
        )
        return response.message.content[0].text


    def translate(self, original, name, langauge, location=None):
        if original == {}:
            return {}
        source = langauge
        if name == "DeepL":
            for key in original:
                original[key] = deepl.translate(source_language="JA", target_language="EN", text=original[key])
            return original
        elif name == "MyMemory":
            for key in original:
                original[key] = MyMemoryTranslator(source="ja", target='en').translate(original[key])
            return original
        elif name == "Google":
            for jap in original:
                original[jap] = str(ts.google(original[jap]))
            return original
        elif name == "Bing":
            for jap in original:   
                original[jap] = str(ts.bing(original[jap]))
            return original
        elif name == "Youdao":
            for jap in original:
                original[jap] = str(ts.youdao(original[jap]))
                time.sleep(5)
            return original
        elif name == "Cohere":
            return self.cohere(original, location)
    
    def addNewLine(self, img, engDict, rectDict, font, scale, thickness):
        newDict = {}
        for key in rectDict:
            if key not in engDict:
                continue
            coordinate, coordinate1 = tuple(rectDict[key])
            x, y = coordinate
            x1, y1 = coordinate1
            newDict[key] = self.wrap_text_in_rectangle(img, engDict[key], x, y, (x1-x), (y1-y), font, scale, thickness)
        return newDict

    def _render_font(self, size):
        if size not in self._render_fonts:
            windows_dir = os.environ.get("WINDIR", r"C:\Windows")
            font_paths = [
                os.path.join(windows_dir, "Fonts", name)
                for name in ("arial.ttf", "segoeui.ttf", "tahoma.ttf")
            ]
            font_paths.append("DejaVuSans.ttf")
            for path in font_paths:
                try:
                    self._render_fonts[size] = ImageFont.truetype(path, size)
                    break
                except OSError:
                    continue
            else:
                self._render_fonts[size] = ImageFont.load_default()
        return self._render_fonts[size]

    def wrap_text_in_rectangle(self, image, text, x, y, width, height, font_face, font_scale, thickness):
        padding = 3
        available_width = max(0, int(width) - padding * 2)
        available_height = max(0, int(height) - padding * 2)
        text = str(text or "").strip()
        if not text or available_width == 0 or available_height == 0:
            return "", 1

        initial_size = max(1, int(available_height * 0.75))
        measure = ImageDraw.Draw(Image.new("RGB", (1, 1)))

        def text_width(value, font):
            bbox = measure.textbbox((0, 0), value, font=font)
            return bbox[2] - bbox[0]

        def wrap_at_size(size):
            font = self._render_font(size)
            lines = []
            for paragraph in text.splitlines() or [text]:
                current = ""
                for word in paragraph.split():
                    candidate = f"{current} {word}".strip()
                    if text_width(candidate, font) <= available_width:
                        current = candidate
                        continue

                    if current:
                        lines.append(current)
                        current = ""

                    fragment = ""
                    for character in word:
                        candidate = fragment + character
                        if fragment and text_width(candidate, font) > available_width:
                            lines.append(fragment)
                            fragment = character
                        else:
                            fragment = candidate
                    current = fragment

                if current or not lines:
                    lines.append(current)

            bbox = font.getbbox("Ag")
            line_height = max(1, bbox[3] - bbox[1])
            line_spacing = max(1, size // 5)
            total_height = len(lines) * line_height + max(0, len(lines) - 1) * line_spacing
            fits = (
                total_height <= available_height
                and all(
                    text_width(line, font) <= available_width
                    for line in lines
                )
            )
            return lines, font, line_height, line_spacing, fits

        for size in range(initial_size, 0, -1):
            lines, font, line_height, line_spacing, fits = wrap_at_size(size)
            if fits:
                return "\n".join(lines), size

        lines, font, line_height, line_spacing, _ = wrap_at_size(1)
        max_lines = max(1, (available_height + line_spacing) // (line_height + line_spacing))
        lines = lines[:max_lines]
        if lines:
            last_line = lines[-1]
            if text_width("…", font) > available_width:
                return "", 1
            while last_line and text_width(last_line + "…", font) > available_width:
                last_line = last_line[:-1]
            lines[-1] = last_line + "…"
        return "\n".join(lines), 1


    def getRatio(self, img):
        img = cv2.imread(img)
        aspect_ratio = 1
        height, width, _ = img.shape
        if width > height:
            aspect_ratio = width / height
        else:
            aspect_ratio = height/ width
        return aspect_ratio


    
    def write(self, img, dict1, list1, font, thick):
        if dict1 == {}:
            return img
        rendered_image = Image.fromarray(img)
        draw = ImageDraw.Draw(rendered_image)
        for value in dict1:
            if value not in list1:
                continue
            try:
                (x1, y1), (x2, y2) = dict1[value]
                wrapped_text, font_size = list1[value]
                draw.rectangle((x1, y1, x2, y2), fill=(255, 255, 255))
                draw.rectangle((x1, y1, x2, y2), outline=(0, 255, 255), width=2)
                selected_font = self._render_font(font_size)
                line_bbox = selected_font.getbbox("Ag")
                line_height = max(1, line_bbox[3] - line_bbox[1])
                line_spacing = max(1, font_size // 5)
                for line_number, line in enumerate(wrapped_text.splitlines()):
                    line_top = y1 + 3 + line_number * (line_height + line_spacing)
                    text_bbox = draw.textbbox((0, 0), line, font=selected_font)
                    draw.text(
                        (x1 + 3, line_top - text_bbox[1]),
                        line,
                        fill=(255, 0, 0),
                        font=selected_font,
                    )
            except:
                logger.exception("Mystery")
                continue
        return np.asarray(rendered_image)