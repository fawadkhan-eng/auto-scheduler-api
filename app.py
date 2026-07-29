from flask import Flask, request, jsonify
from ortools.sat.python import cp_model

app = Flask(__name__)

@app.route('/solve', methods=['POST'])
def solve_schedule():
    data = request.json
    try:
        num_days = data['totalDays']
        overlap_days = data['overlapDays']
        employees = data['employees']
        brand_targets = data['brands']
        
        model = cp_model.CpModel()
        shifts = {}
        shift_types = ['A', 'B', 'C', 'OFF', 'ST', 'AL', 'MC', 'UL', 'OL']
        
        # 1. CREATE VARIABLES
        for e in range(len(employees)):
            for d in range(num_days):
                for s in shift_types:
                    shifts[(e, d, s)] = model.NewBoolVar(f'shift_e{e}_d{d}_s{s}')

        objective_terms = []

        # 2. HARD CONSTRAINTS (Must obey physics, leaves, and rests)
        for e, emp in enumerate(employees):
            # A. Exactly one shift per day
            for d in range(num_days):
                model.AddExactlyOne(shifts[(e, d, s)] for s in shift_types)
                
            # B. Protect Leaves (AL, MC, etc.)
            for al_day in emp['leave_indices']:
                if al_day < num_days:
                    model.Add(shifts[(e, al_day, 'AL')] == 1)

            # C. Overlap Days (Strict History from July)
            for d in range(overlap_days):
                hist_s = emp['last7'][7 - overlap_days + d].upper()
                if hist_s in shift_types and d not in emp['leave_indices']:
                    model.Add(shifts[(e, d, hist_s)] == 1)

            # D. Health Law: No C -> A or C -> B
            for d in range(num_days - 1):
                model.AddImplication(shifts[(e, d, 'C')], shifts[(e, d+1, 'A')].Not())
                model.AddImplication(shifts[(e, d, 'C')], shifts[(e, d+1, 'B')].Not())

            # E. Weekly Rest Quota (Strict 7-day chunks)
            for w in range((num_days - overlap_days) // 7):
                start_d = overlap_days + (w * 7)
                end_d = start_d + 7
                
                als_in_week = sum(1 for d in range(start_d, end_d) if d in emp['leave_indices'])
                expected_rests = emp['limit']
                if expected_rests + als_in_week > 7:
                    expected_rests = max(0, 7 - als_in_week)
                    
                rests = [shifts[(e, d, 'OFF')] for d in range(start_d, end_d)] + \
                        [shifts[(e, d, 'ST')] for d in range(start_d, end_d)]
                model.Add(sum(rests) == expected_rests)

        # 3. SOFT CONSTRAINTS (Brand Minimums) - Allows schedule to print even if short!
        for d in range(overlap_days, num_days):
            for b_name, b_reqs in brand_targets.items():
                capable_emps = [e for e, emp in enumerate(employees) if b_name in emp['brands']]
                if capable_emps:
                    for shift_val, min_req in [('A', b_reqs['minA']), ('B', b_reqs['minB']), ('C', b_reqs['minC'])]:
                        if min_req > 0:
                            # Create a "shortage" variable
                            shortage = model.NewIntVar(0, min_req, f'shortage_d{d}_{b_name}_{shift_val}')
                            
                            # Shift Count + Shortage must meet the minimum
                            model.Add(sum(shifts[(e, d, shift_val)] for e in capable_emps) + shortage >= min_req)
                            
                            # Massive penalty for every single seat we are short
                            objective_terms.append(shortage * -10000)

        # Maximize the score (which means minimizing the shortages)
        model.Maximize(sum(objective_terms))

        # 4. SOLVE
        solver = cp_model.CpSolver()
        solver.parameters.max_time_in_seconds = 45.0 # Forces answer before Google times out
        status = solver.Solve(model)

        # Because we softened the headcount constraints, it will ALWAYS be FEASIBLE now.
        if status in (cp_model.OPTIMAL, cp_model.FEASIBLE):
            output = {}
            for e, emp in enumerate(employees):
                emp_schedule = []
                for d in range(num_days):
                    for s in shift_types:
                        if solver.Value(shifts[(e, d, s)]) == 1:
                            emp_schedule.append(s)
                            break
                output[emp['id']] = emp_schedule
            return jsonify({"status": "success", "schedule": output})
        else:
            return jsonify({"status": "failed", "message": "Failed. Check if rest limits + leaves force a literal impossible week (e.g. 8 leaves in 7 days)."})

    except Exception as ex:
        return jsonify({"status": "error", "message": str(ex)})

@app.route('/', methods=['GET'])
def health_check():
    return "Schedule Engine is Online!"

if __name__ == '__main__':
    app.run(host='0.0.0.0', port=8080)
