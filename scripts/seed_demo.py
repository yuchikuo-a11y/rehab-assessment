"""產生示範資料：單元、各題型題目、一個班級與學生。

用法（專案根目錄）：
    python -m scripts.seed_demo

學生登入代碼會印在畫面上並寫入 data/demo_codes.csv（只有這次看得到明碼）。
題目內容為教學示範用，正式使用前請由授課老師審閱。
"""
import csv

from sqlalchemy import select

from app.config import BASE_DIR
from app.database import SessionLocal
from app.main import init_db
from app.models import Question, QuestionOption, SchoolClass, Student, Unit
from app.security import generate_access_code, hash_secret

UNITS = {
    "肌肉骨骼解剖": [
        ("single", 1, "肩關節旋轉肌袖不包括下列哪一條肌肉？", ["三角肌", "棘上肌", "棘下肌", "肩胛下肌"], [0], 2),
        ("single", 2, "腰椎間盤突出最常發生於哪一節段？", ["L4-L5", "T11-T12", "L1-L2", "C1-C2"], [0], 2),
        ("multiple", 2, "下列哪些肌肉屬於髖關節屈肌？", ["髂腰肌", "股直肌", "臀大肌", "縫匠肌"], [0, 1, 3], 3),
        ("true_false", 1, "膝關節的前十字韌帶主要防止脛骨向前位移。", ["是", "非"], [0], 1),
        ("short_answer", 3, "請說明肩夾擠症候群的成因，並列舉兩項可能受夾擠的結構。", [], [], 6,
         "肩峰下空間狹窄，手臂上舉時結構受壓迫。常見受夾擠結構：棘上肌腱、肩峰下滑液囊、肱二頭肌長頭腱。",
         "說明成因（肩峰下空間狹窄或上舉時壓迫）2 分；每正確列舉一項受夾擠結構 2 分，最多 4 分。"),
    ],
    "推拿手法": [
        ("single", 1, "滾法主要以手的哪個部位著力？", ["小魚際及掌背尺側", "指尖", "掌根", "拇指指腹"], [0], 2),
        ("multiple", 1, "下列哪些屬於擠壓類手法？", ["按法", "拿法", "捏法", "抖法"], [0, 1, 2], 3),
        ("true_false", 1, "施行推拿時，手法力道應由輕而重、循序漸進。", ["是", "非"], [0], 1),
        ("single", 2, "一指禪推法的操作要求，下列何者正確？", ["沉肩垂肘、懸腕", "聳肩抬肘", "手腕僵直固定", "以掌根快速拍打"], [0], 2),
        ("short_answer", 2, "請列舉三項推拿的禁忌症。", [], [], 6,
         "骨折或脫位未復位、皮膚破損或感染、出血性疾病、惡性腫瘤部位、急性傳染病。",
         "每列出一項正確禁忌症給 2 分，最多 6 分；列出錯誤項目（如一般肌肉痠痛）不給分。"),
    ],
    "傷科評估與安全": [
        ("single", 1, "急性踝關節扭傷 48 小時內的處置原則為何？", ["休息、冰敷、加壓、抬高", "熱敷與重手法推拿", "立即大範圍伸展", "完全不需處理"], [0], 2),
        ("true_false", 2, "個案出現下肢麻木合併大小便失禁時，應先轉介醫師。", ["是", "非"], [0], 1),
        ("multiple", 3, "下列哪些徵象出現時應停止操作並轉介就醫？", ["持續夜間劇痛", "不明原因體重減輕", "運動後輕微痠痛", "外傷後骨骼變形"], [0, 1, 3], 3),
        ("short_answer", 3, "個案主訴下背痛，請說明你在操作前應確認的三項安全評估重點。", [], [], 6,
         "是否有紅旗徵象（如馬尾症候群、腫瘤病史、發燒）、近期外傷或骨折可能、用藥與慢性病史（如骨質疏鬆、抗凝血劑）。",
         "每列出一項合理的安全評估重點並簡述理由給 2 分，最多 6 分。"),
    ],
}

STUDENTS = [("D11501", "林怡君"), ("D11502", "陳柏翰"), ("D11503", "張雅婷"), ("D11504", "王俊傑"), ("D11505", "李佳穎")]


def main() -> None:
    init_db()
    with SessionLocal() as db:
        if db.scalar(select(Unit).limit(1)):
            print("資料庫已有資料，略過示範資料。")
            return
        for order, (unit_name, questions) in enumerate(UNITS.items()):
            unit = Unit(name=unit_name, sort_order=order)
            db.add(unit)
            for row in questions:
                qtype, diff, stem, options, correct, points = row[:6]
                ref, rubric = (row[6], row[7]) if len(row) > 6 else ("", "")
                q = Question(unit=unit, type=qtype, difficulty=diff, stem=stem, default_points=points,
                             reference_answer=ref, rubric=rubric)
                q.options = [QuestionOption(label="ABCD"[i], content=c, is_correct=i in correct, sort_order=i)
                             for i, c in enumerate(options)]
                db.add(q)
        cls = SchoolClass(name="整復一甲", school_year="115")
        db.add(cls)
        codes = []
        for no, name in STUDENTS:
            code = generate_access_code()
            db.add(Student(school_class=cls, student_no=no, name=name, access_code_hash=hash_secret(code)))
            codes.append((no, name, code))
        db.commit()

    out = BASE_DIR / "data" / "demo_codes.csv"
    with out.open("w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(["學號", "姓名", "登入代碼"])
        w.writerows(codes)
    print("已建立示範資料。學生登入代碼：")
    for no, name, code in codes:
        print(f"  {no} {name}：{code}")
    print(f"（同時寫入 {out}）")


if __name__ == "__main__":
    main()
