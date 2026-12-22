# pip install pypdf
from pypdf import PdfReader, PdfWriter

src = r"C:\Users\me\Downloads\KLTN\input\pdf\--Thong tin ung ho qua STK VCB 0011001932418 ngay 13.09.2024.pdf"
r = PdfReader(src)
w = PdfWriter()
for i in [0, 1, 2, 6000, 6001, len(r.pages) - 1]:   # số trang tính từ 0
    w.add_page(r.pages[i])
w.write(r"C:\Users\me\Downloads\KLTN\sample.pdf")