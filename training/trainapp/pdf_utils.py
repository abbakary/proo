import os
import re
import tempfile
from pathlib import Path
from typing import Dict, List, Tuple, Any, Optional
from django.utils import timezone

try:
    import fitz
except ImportError:
    fitz = None


class PDFQuestionDetector:
    """Detects question positions in PDF files using text extraction and regex patterns."""

    QUESTION_PATTERNS = [
        (r'^\s*(\d+)\s*\(\s*([a-zA-Z])\s*\)\s*[\.\):\-]?\s*', 'subpart'),
        (r'^\s*(\d+)\s*([a-zA-Z])\s*[\)\.\:\-]\s*', 'subpart'),
        (r'^\s*(0?[0-9]+)\s+[\-]\s*', 'simple'),
        (r'^\s*(\d+)\s*[\.\):\-]\s*', 'simple'),
        (r'^\s*Q\s*(\d+)\s*[\.\):\-]?\s*', 'simple'),
        (r'^\s*Question\s+(\d+)\s*[\.\):\-]?\s*', 'simple'),
        (r'^\s*\(\s*(\d+)\s*\)\s*', 'simple'),
        (r'^\s*(\d+)\s+', 'simple'),
    ]

    def __init__(self, pdf_path: str):
        if fitz is None:
            raise ImportError("PyMuPDF (fitz) is required for PDF processing. Install it with: pip install PyMuPDF")

        self.pdf_path = pdf_path
        self.doc = None
        self.question_mapping = {}
        self.detected_questions = []
        
    def open_pdf(self) -> bool:
        """Open the PDF file and validate it."""
        try:
            self.doc = fitz.open(self.pdf_path)
            return True
        except Exception as e:
            raise ValueError(f"Failed to open PDF: {str(e)}")
    
    def close_pdf(self):
        """Close the PDF document."""
        if self.doc:
            self.doc.close()
            self.doc = None
    
    def extract_text_with_coordinates(self) -> List[Dict[str, Any]]:
        """Extract text with position coordinates from the PDF."""
        if not self.doc:
            self.open_pdf()
        
        text_blocks = []
        
        for page_num in range(len(self.doc)):
            page = self.doc[page_num]
            text_dict = page.get_text("dict")
            
            for block in text_dict.get("blocks", []):
                if block["type"] == 0:
                    for line in block.get("lines", []):
                        for span in line.get("spans", []):
                            text = span.get("text", "").strip()
                            if text:
                                bbox = span.get("bbox", (0, 0, 0, 0))
                                text_blocks.append({
                                    "text": text,
                                    "page": page_num,
                                    "x0": bbox[0],
                                    "y0": bbox[1],
                                    "x1": bbox[2],
                                    "y1": bbox[3],
                                })
        
        return text_blocks
    
    def detect_questions(self) -> Dict[str, Dict[str, Any]]:
        """Detect question numbers and their positions in the PDF."""
        text_blocks = self.extract_text_with_coordinates()

        question_mapping = {}
        detected_questions = []

        for block in text_blocks:
            text = block["text"]
            for pattern, question_type in self.QUESTION_PATTERNS:
                match = re.match(pattern, text)
                if match:
                    try:
                        if question_type == 'subpart':
                            main_num = int(match.group(1))
                            sub_letter = match.group(2).lower()
                            question_id = f"{main_num}{sub_letter}"
                        else:
                            raw_num = match.group(1).strip()
                            question_id = str(int(raw_num))

                        if question_id not in question_mapping:
                            question_mapping[question_id] = {
                                "page": block["page"],
                                "x": float(block["x0"]),
                                "y": float(block["y0"]),
                                "text": text,
                                "question_type": question_type,
                            }
                            detected_questions.append(question_id)
                    except (ValueError, IndexError, AttributeError):
                        continue

        self.detected_questions = self._sort_questions(detected_questions)
        self.question_mapping = {str(q): question_mapping[q] for q in self.detected_questions}
        self.detected_questions = sorted(detected_questions)

        return self.question_mapping
    
    def _sort_questions(self, questions: List[str]) -> List[str]:
        """Sort questions in natural order."""
        def sort_key(q: str) -> Tuple[int, str]:
            match = re.match(r'^(\d+)([a-z])?$', str(q))
            if match:
                main_num = int(match.group(1))
                sub_letter = match.group(2) or ''
                return (main_num, sub_letter)
            return (999, q)

        return sorted(questions, key=sort_key)

    def get_question_mapping(self) -> Dict[str, Any]:
        """Return the detected question mapping."""
        return self.question_mapping

    def get_detected_question_count(self) -> int:
        """Return the count of detected questions."""
        return len(self.detected_questions)


class PDFMarker:
    """Marks PDF submissions with correct/incorrect indicators and score summary."""

    def __init__(self, pdf_path: str, output_path: str):
        if fitz is None:
            raise ImportError("PyMuPDF (fitz) is required for PDF processing. Install it with: pip install PyMuPDF")
        
        self.pdf_path = pdf_path
        self.output_path = output_path
        self.doc = None
        self.question_mapping = {}
    
    def open_pdf(self) -> bool:
        """Open the PDF file for editing."""
        try:
            self.doc = fitz.open(self.pdf_path)
            return True
        except Exception as e:
            raise ValueError(f"Failed to open PDF: {str(e)}")
    
    def close_pdf(self):
        """Close the PDF document."""
        if self.doc:
            self.doc.close()
            self.doc = None
    
    def set_question_mapping(self, question_mapping: Dict[str, Any]):
        """Set the question position mapping."""
        self.question_mapping = question_mapping
    
    def overlay_marks(self, marks: Dict[str, bool]) -> bool:
        """
        Overlay checkmarks or cross marks on the PDF.
        """
        if not self.doc:
            self.open_pdf()

        try:
            for question_id, is_correct in marks.items():
                question_str = str(question_id)
                if question_str not in self.question_mapping:
                    continue

                question_info = self.question_mapping[question_str]
                page_num = question_info["page"]
                x = question_info["x"]
                y = question_info["y"]

                if page_num >= len(self.doc):
                    continue

                page = self.doc[page_num]
                
                # Use different marking methods - try drawing shapes first
                insertion_x = x + 250
                insertion_y = y

                if is_correct:
                    # Draw a green checkmark using lines
                    self._draw_checkmark(page, insertion_x, insertion_y)
                else:
                    # Draw a red cross using lines
                    self._draw_cross(page, insertion_x, insertion_y)

            return True
        except Exception as e:
            raise ValueError(f"Failed to overlay marks: {str(e)}")
    
    def _draw_checkmark(self, page, x: float, y: float):
        """Draw a checkmark using lines."""
        try:
            # Draw checkmark shape using lines (green)
            points = [
                (x, y + 10),
                (x + 5, y + 15),
                (x + 15, y - 5)
            ]
            # Draw the checkmark lines
            page.draw_line(points[0], points[1], color=(0, 0.5, 0), width=3)
            page.draw_line(points[1], points[2], color=(0, 0.5, 0), width=3)
            
            # Add a circle around it for visibility
            page.draw_circle((x + 8, y + 5), 12, color=(0, 0.5, 0), fill=None, width=2)
        except Exception:
            # Fallback: try text without font specification
            try:
                page.insert_text(
                    (x, y),
                    "✓",
                    fontsize=24,
                    color=(0, 0.5, 0),
                )
            except Exception:
                # Final fallback
                page.insert_text(
                    (x, y),
                    "[OK]",
                    fontsize=12,
                    color=(0, 0.5, 0),
                )
    
    def _draw_cross(self, page, x: float, y: float):
        """Draw a cross using lines."""
        try:
            # Draw cross shape using lines (red)
            # First diagonal
            page.draw_line((x - 8, y - 8), (x + 8, y + 8), color=(1, 0, 0), width=3)
            # Second diagonal
            page.draw_line((x - 8, y + 8), (x + 8, y - 8), color=(1, 0, 0), width=3)
            
            # Add a circle around it for visibility
            page.draw_circle((x, y), 12, color=(1, 0, 0), fill=None, width=2)
        except Exception:
            # Fallback: try text without font specification
            try:
                page.insert_text(
                    (x, y),
                    "✗",
                    fontsize=24,
                    color=(1, 0, 0),
                )
            except Exception:
                # Final fallback
                page.insert_text(
                    (x, y),
                    "[X]",
                    fontsize=12,
                    color=(1, 0, 0),
                )
    
    def add_score_summary(self, driver_name: str, exam_title: str, correct_count: int, total_questions: int, exam_date: str = "") -> bool:
        """
        Add a score summary box to the first page of the PDF.
        """
        if not self.doc or len(self.doc) == 0:
            self.open_pdf()

        try:
            page = self.doc[0]
            percentage = (correct_count / total_questions * 100) if total_questions > 0 else 0

            summary_lines = [
                "=" * 60,
                "EXAM MARKING SUMMARY",
                "=" * 60,
                f"Driver: {driver_name}",
                f"Exam: {exam_title}",
                f"Score: {correct_count}/{total_questions} ({percentage:.1f}%)",
            ]

            if exam_date:
                summary_lines.append(f"Date: {exam_date}")

            summary_lines.append("=" * 60)
            summary_lines.append("")
            summary_lines.append("Legend: ✓ = Correct Answer | ✗ = Incorrect Answer")
            summary_lines.append("=" * 60)

            y_pos = 30
            line_height = 20

            for i, line in enumerate(summary_lines):
                font_size = 14 if i in [1, len(summary_lines)-2] else 12
                
                try:
                    page.insert_text(
                        (40, y_pos),
                        line,
                        fontsize=font_size,
                        color=(0, 0, 0),
                    )
                except Exception:
                    # Simple fallback
                    try:
                        page.insert_text(
                            (40, y_pos),
                            line,
                            fontsize=font_size - 2,
                            color=(0, 0, 0),
                        )
                    except Exception:
                        pass

                y_pos += line_height

            return True
        except Exception as e:
            raise ValueError(f"Failed to add score summary: {str(e)}")
    
    def save_marked_pdf(self) -> bool:
        """Save the marked PDF to the output path."""
        try:
            if not self.doc:
                raise ValueError("No PDF document is open")
            
            os.makedirs(os.path.dirname(self.output_path) or ".", exist_ok=True)
            self.doc.save(self.output_path)
            return True
        except Exception as e:
            raise ValueError(f"Failed to save marked PDF: {str(e)}")


def detect_questions_in_pdf(pdf_path: str) -> Tuple[Dict[int, Dict[str, Any]], int]:
    """
    Detect questions in a PDF file.
    """
    detector = PDFQuestionDetector(pdf_path)
    try:
        detector.open_pdf()
        question_mapping = detector.detect_questions()
        count = detector.get_detected_question_count()
        return question_mapping, count
    finally:
        detector.close_pdf()


def mark_pdf_submission(
    source_pdf: str,
    output_pdf: str,
    driver_name: str,
    exam_title: str,
    marks: Dict[str, bool],
    question_mapping: Dict[str, Any],
    exam_date: str = ""
) -> bool:
    """
    Create a marked PDF submission with overlaid marks and score summary.
    """
    marker = PDFMarker(source_pdf, output_pdf)
    try:
        marker.open_pdf()
        marker.set_question_mapping(question_mapping)

        correct_count = sum(1 for is_correct in marks.values() if is_correct)
        total_questions = len(marks)

        marker.overlay_marks(marks)
        marker.add_score_summary(driver_name, exam_title, correct_count, total_questions, exam_date)
        marker.save_marked_pdf()

        return True
    except Exception as e:
        raise ValueError(f"Error marking PDF: {str(e)}")
    finally:
        marker.close_pdf()


def generate_driver_detail_pdf(driver, submissions_data: List[Dict[str, Any]]) -> str:
    """
    Generate a comprehensive PDF report of a driver's profile and exam history.
    """
    if fitz is None:
        raise ImportError("PyMuPDF (fitz) is required for PDF processing. Install it with: pip install PyMuPDF")

    try:
        doc = fitz.open()
        page = doc.new_page()

        y_pos = 40
        line_height = 22
        section_height = 28

        header_color = (51, 126, 234)
        text_color = (0, 0, 0)

        # Use default fonts only
        page.insert_text(
            (40, y_pos),
            "DRIVER PROFILE & EXAM HISTORY REPORT",
            fontsize=18,
            color=header_color,
        )
        y_pos += section_height

        page.insert_text(
            (40, y_pos),
            "-" * 90,
            fontsize=10,
            color=header_color,
        )
        y_pos += line_height

        page.insert_text(
            (40, y_pos),
            "DRIVER INFORMATION",
            fontsize=14,
            color=header_color,
        )
        y_pos += line_height

        driver_info = [
            ("Name:", f"{driver.first_name} {driver.last_name}"),
            ("License No:", driver.license_no or "N/A"),
            ("Company:", driver.company or "N/A"),
            ("Batch:", driver.batch.name if driver.batch else "Not Assigned"),
            ("Phone:", driver.phone or "N/A"),
            ("Profile Created:", driver.created_at.strftime("%d-%m-%Y %H:%M")),
            ("Last Updated:", driver.updated_at.strftime("%d-%m-%Y %H:%M")),
        ]

        for label, value in driver_info:
            page.insert_text(
                (60, y_pos),
                f"{label}",
                fontsize=11,
                color=text_color,
            )
            page.insert_text(
                (200, y_pos),
                str(value),
                fontsize=11,
                color=text_color,
            )
            y_pos += line_height

        y_pos += section_height // 2

        page.insert_text(
            (40, y_pos),
            "-" * 90,
            fontsize=10,
            color=header_color,
        )
        y_pos += line_height

        page.insert_text(
            (40, y_pos),
            "EXAM SUBMISSION HISTORY",
            fontsize=14,
            color=header_color,
        )
        y_pos += line_height

        if submissions_data:
            x_exam = 60
            x_date = 250
            x_score = 400
            x_status = 500

            page.insert_text(
                (x_exam, y_pos),
                "Exam Title",
                fontsize=10,
                color=header_color,
            )
            page.insert_text(
                (x_date, y_pos),
                "Date",
                fontsize=10,
                color=header_color,
            )
            page.insert_text(
                (x_score, y_pos),
                "Score",
                fontsize=10,
                color=header_color,
            )
            page.insert_text(
                (x_status, y_pos),
                "Status",
                fontsize=10,
                color=header_color,
            )
            y_pos += line_height

            page.insert_text(
                (40, y_pos),
                "-" * 90,
                fontsize=10,
                color=header_color,
            )
            y_pos += line_height

            for sub in submissions_data:
                submission = sub['submission']
                exam = sub['exam']

                exam_title = exam.title[:40]
                date_str = submission.created_at.strftime("%d-%m-%Y")
                score_str = f"{submission.score}/{exam.total_marks}" if submission.score else "Pending"
                status_str = sub['status']

                page.insert_text(
                    (x_exam, y_pos),
                    exam_title,
                    fontsize=10,
                    color=text_color,
                )
                page.insert_text(
                    (x_date, y_pos),
                    date_str,
                    fontsize=10,
                    color=text_color,
                )
                page.insert_text(
                    (x_score, y_pos),
                    score_str,
                    fontsize=10,
                    color=text_color,
                )

                status_color = (0, 128, 0) if status_str == "Scored" else (255, 140, 0)
                page.insert_text(
                    (x_status, y_pos),
                    status_str,
                    fontsize=10,
                    color=status_color,
                )
                y_pos += line_height

                if y_pos > 750:
                    page = doc.new_page()
                    y_pos = 40

            y_pos += line_height
        else:
            page.insert_text(
                (60, y_pos),
                "No submissions yet.",
                fontsize=11,
                color=text_color,
            )
            y_pos += line_height

        page.insert_text(
            (40, y_pos),
            "-" * 90,
            fontsize=10,
            color=header_color,
        )
        y_pos += line_height

        page.insert_text(
            (40, y_pos),
            f"Report Generated: {timezone.now().strftime('%d-%m-%Y %H:%M:%S')}",
            fontsize=9,
            color=(128, 128, 128),
        )

        output_path = os.path.join(
            tempfile.gettempdir(),
            f"driver_report_{driver.id}_{timezone.now().strftime('%Y%m%d_%H%M%S')}.pdf"
        )

        doc.save(output_path)
        doc.close()

        return output_path

    except Exception as e:
        raise ValueError(f"Error generating driver detail PDF: {str(e)}")