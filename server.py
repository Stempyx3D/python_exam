from flask import Flask, request

app = Flask(__name__)

records = {}

@app.get("/records")
def get_records():
    return list(records.values())

@app.put("/records/<id>")
def save_record(id):
    records[id] = request.get_json()
    return {"message": "Saved"}, 200

if __name__ == "__main__":
    app.run(port=5000)